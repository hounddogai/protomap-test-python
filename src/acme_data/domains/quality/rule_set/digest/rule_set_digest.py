"""Rule set digests: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RuleSetDigestStatus(StrEnum):
    """Where a rule set digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RuleSetDigest:
    """One rule set digest, with what the planners need to act on it."""

    code: str
    label: str
    visible: bool
    null_ratio: float
    quantity: int
    category: str
    owner_team: str
    batch_size: int
    starts_at: int
    segment: str
    weight: float
    status: RuleSetDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RuleSetDigestStatus) -> bool:
        match self.status:
            case RuleSetDigestStatus.IDLE:
                return next_ == RuleSetDigestStatus.WARMING or next_ == RuleSetDigestStatus.DRAINING
            case RuleSetDigestStatus.WARMING:
                return next_ == RuleSetDigestStatus.READY or next_ == RuleSetDigestStatus.STOPPED
            case RuleSetDigestStatus.READY:
                match next_:
                    case RuleSetDigestStatus.DRAINING | RuleSetDigestStatus.STOPPED:
                        return True
                return False
            case RuleSetDigestStatus.DRAINING:
                return next_ == RuleSetDigestStatus.STOPPED
        return False

    def move_to(self, next_: RuleSetDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(float(self.batch_size) + float(self.quantity), 2)

    def copy(self) -> RuleSetDigest:
        return RuleSetDigest(
            code=self.code,
            label=self.label,
            visible=self.visible,
            null_ratio=self.null_ratio,
            quantity=self.quantity,
            category=self.category,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            starts_at=self.starts_at,
            segment=self.segment,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rule_set_digest(code: str, label: str) -> RuleSetDigest:
    """Starts a rule set digest in status idle."""
    return RuleSetDigest(
        code=code,
        label=label,
        visible=False,
        null_ratio=0.0,
        quantity=0,
        category="",
        owner_team="",
        batch_size=0,
        starts_at=0,
        segment="",
        weight=0.0,
        status=RuleSetDigestStatus.IDLE,
    )


class RuleSetDigestRule(Protocol):
    """A rule a rule set digest must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetDigest) -> list[str]: ...


@dataclass
class RuleSetDigestOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RuleSetDigest) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetDigestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetDigest) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetDigestVisibleGuardRule:
    limit: float

    def check(self, item: RuleSetDigest) -> list[str]:
        if item.visible and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while visible"]
        return []


@dataclass
class RuleSetDigestValidator:
    """Runs every rule of a rule set digest."""

    rules: list[RuleSetDigestRule]

    def validate(self, item: RuleSetDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_digest_validator() -> RuleSetDigestValidator:
    return RuleSetDigestValidator(
        rules=[RuleSetDigestOwnerTeamLengthRule(max_length=80), RuleSetDigestStartsAtRangeRule(min=16, max=1000), RuleSetDigestVisibleGuardRule(limit=1.7)],
    )


class RuleSetDigestStore(Protocol):
    """Keeps rule set digests by code."""

    def find(self, code: str) -> RuleSetDigest | None: ...

    def save(self, item: RuleSetDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetDigest]: ...


@dataclass
class MemoryRuleSetDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetDigest]
    order: list[str]

    def find(self, code: str) -> RuleSetDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetDigest) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[RuleSetDigest]:
        out: list[RuleSetDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_digest_store() -> RuleSetDigestStore:
    return MemoryRuleSetDigestStore(items={}, order=[])


@dataclass
class CachedRuleSetDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetDigestStore
    entries: dict[str, RuleSetDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetDigest]:
        return self.inner.list()


def new_cached_rule_set_digest_store(inner: MemoryRuleSetDigestStore, ttl: int, clock: Clock) -> RuleSetDigestStore:
    return CachedRuleSetDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetDigestQuery:
    """Selects rule set digests. Empty fields match all."""

    category: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetDigest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetDigest]) -> list[RuleSetDigest]:
        matched: list[RuleSetDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_digests(store: RuleSetDigestStore, query: RuleSetDigestQuery) -> list[RuleSetDigest]:
    return query.apply(store.list())


class RuleSetDigestAdjuster(Protocol):
    """One step of the rule set digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetDigest, value: float) -> float: ...


@dataclass
class PercentRuleSetDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRuleSetDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRuleSetDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryRuleSetDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: RuleSetDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRuleSetDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRuleSetDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RuleSetDigestEngine:
    """Runs the rule set digest steps in order and keeps a trace of each."""

    steps: list[RuleSetDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RuleSetDigest) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rule_set_digest_engine(flags: Registry) -> RuleSetDigestEngine:
    return RuleSetDigestEngine(
        steps=[PercentRuleSetDigestAdjuster(percent=-20.2), TieredRuleSetDigestAdjuster(bounds=[850.0, 8432.0], rates=[1.05, 0.96]), RoundingRuleSetDigestAdjuster(step=5.0), CategoryRuleSetDigestAdjuster(factors={"east": 0.73, "central": 0.97, "west": 0.94}), FlaggedRuleSetDigestAdjuster(flags=flags, flag="rule-set-digest-global", percent=-3.1), MinimumRuleSetDigestAdjuster(minimum=31.4)],
        trace=[],
        floor=0.3,
        ceiling=86826.3,
    )


@dataclass
class RuleSetDigestView:
    """How screens and exports show a rule set digest."""

    code_text: str
    label_text: str
    visible: str
    null_ratio: str
    quantity: str
    category: str
    owner_team_text: str
    batch_size: str
    starts_at: str
    segment: str
    weight_text: str
    status_label: str


def to_rule_set_digest_view(item: RuleSetDigest) -> RuleSetDigestView:
    return RuleSetDigestView(
        code_text=truncate(item.code, 80),
        label_text=item.label,
        visible=f"{item.visible}",
        null_ratio=format(item.null_ratio, ".2f"),
        quantity=str(item.quantity),
        category=item.category,
        owner_team_text=item.owner_team,
        batch_size=str(item.batch_size),
        starts_at=str(item.starts_at),
        segment=item.segment,
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_digest_views(items: list[RuleSetDigest]) -> list[RuleSetDigestView]:
    views: list[RuleSetDigestView] = []
    for item in items:
        views.append(to_rule_set_digest_view(item))
    return views


def sum_rule_set_digest_view(view: RuleSetDigestView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_quantity = int(view.quantity)
    parsed_batch_size = int(view.batch_size)
    return parsed_null_ratio + float(parsed_quantity) + float(parsed_batch_size)


@dataclass
class RuleSetDigestReport:
    """Totals of rule set digests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_rule_set_digest_report(title: str, items: list[RuleSetDigest], clock: Clock) -> RuleSetDigestReport:
    groups: dict[str, list[RuleSetDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return RuleSetDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_rule_set_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_rule_set_digest(score: float) -> str:
    """Names the band a rule set digest score falls in."""
    if score < 16.4:
        return "watch"
    if score < 19.3:
        return "high"
    if score < 50.1:
        return "critical"
    return "medium"
