"""Regional rule set digests: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalRuleSetDigestStatus(StrEnum):
    """Where a regional rule set digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalRuleSetDigest:
    """A regional rule set digest as the rule set team keeps it."""

    code: str
    name: str
    starts_at: int
    weight: float
    reviewer: str
    active: bool
    duration_minutes: int
    amount: float
    status: RegionalRuleSetDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRuleSetDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalRuleSetDigestStatus) -> bool:
        match self.status:
            case RegionalRuleSetDigestStatus.OPEN:
                match next_:
                    case RegionalRuleSetDigestStatus.RESOLVED | RegionalRuleSetDigestStatus.REOPENED:
                        return True
                return False
            case RegionalRuleSetDigestStatus.IN_REVIEW:
                return next_ == RegionalRuleSetDigestStatus.ARCHIVED
            case RegionalRuleSetDigestStatus.RESOLVED:
                match next_:
                    case RegionalRuleSetDigestStatus.REOPENED:
                        return True
                return False
            case RegionalRuleSetDigestStatus.REOPENED:
                match next_:
                    case RegionalRuleSetDigestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalRuleSetDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional rule set digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'regional rule set digest'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.starts_at) + self.amount, 2)

    def copy(self) -> RegionalRuleSetDigest:
        return RegionalRuleSetDigest(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            weight=self.weight,
            reviewer=self.reviewer,
            active=self.active,
            duration_minutes=self.duration_minutes,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_rule_set_digest(code: str, name: str) -> RegionalRuleSetDigest:
    """Starts a regional rule set digest in status open."""
    return RegionalRuleSetDigest(
        code=code,
        name=name,
        starts_at=0,
        weight=0.0,
        reviewer="",
        active=False,
        duration_minutes=0,
        amount=0.0,
        status=RegionalRuleSetDigestStatus.OPEN,
    )


class RegionalRuleSetDigestRule(Protocol):
    """A rule a regional rule set digest must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRuleSetDigest) -> list[str]: ...


@dataclass
class RegionalRuleSetDigestAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalRuleSetDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class RegionalRuleSetDigestNameLengthRule:
    max_length: int

    def check(self, item: RegionalRuleSetDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRuleSetDigestCodePrefixRule:
    prefix: str

    def check(self, item: RegionalRuleSetDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalRuleSetDigestCodeLengthRule:
    max_length: int

    def check(self, item: RegionalRuleSetDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRuleSetDigestValidator:
    """Runs every rule of a regional rule set digest."""

    rules: list[RegionalRuleSetDigestRule]

    def validate(self, item: RegionalRuleSetDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalRuleSetDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRuleSetDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_rule_set_digest_validator() -> RegionalRuleSetDigestValidator:
    return RegionalRuleSetDigestValidator(
        rules=[RegionalRuleSetDigestAllowedNameRule(allowed=["seasonal"]), RegionalRuleSetDigestNameLengthRule(max_length=3600), RegionalRuleSetDigestCodePrefixRule(prefix="Q"), RegionalRuleSetDigestCodeLengthRule(max_length=80)],
    )


class RegionalRuleSetDigestStore(Protocol):
    """Keeps regional rule set digests by code."""

    def find(self, code: str) -> RegionalRuleSetDigest | None: ...

    def save(self, item: RegionalRuleSetDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalRuleSetDigest]: ...


@dataclass
class MemoryRegionalRuleSetDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalRuleSetDigest]
    order: list[str]

    def find(self, code: str) -> RegionalRuleSetDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalRuleSetDigest) -> None:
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

    def list(self) -> list[RegionalRuleSetDigest]:
        out: list[RegionalRuleSetDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_rule_set_digest_store() -> RegionalRuleSetDigestStore:
    return MemoryRegionalRuleSetDigestStore(items={}, order=[])


@dataclass
class CachedRegionalRuleSetDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalRuleSetDigestStore
    entries: dict[str, RegionalRuleSetDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalRuleSetDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalRuleSetDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalRuleSetDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalRuleSetDigest]:
        return self.inner.list()


def new_cached_regional_rule_set_digest_store(
    inner: MemoryRegionalRuleSetDigestStore,
    ttl: int,
    clock: Clock,
) -> RegionalRuleSetDigestStore:
    return CachedRegionalRuleSetDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalRuleSetDigestQuery:
    """Selects regional rule set digests. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalRuleSetDigest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalRuleSetDigest]) -> list[RegionalRuleSetDigest]:
        matched: list[RegionalRuleSetDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_rule_set_digests(
    store: RegionalRuleSetDigestStore,
    query: RegionalRuleSetDigestQuery,
) -> list[RegionalRuleSetDigest]:
    return query.apply(store.list())


class RegionalRuleSetDigestModifier(Protocol):
    """One step of the regional rule set digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalRuleSetDigest, value: float) -> float: ...


@dataclass
class TieredRegionalRuleSetDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalRuleSetDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRegionalRuleSetDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalRuleSetDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalRuleSetDigestDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: RegionalRuleSetDigest, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class PercentRegionalRuleSetDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalRuleSetDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameRegionalRuleSetDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalRuleSetDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalRuleSetDigestEngine:
    """Runs the regional rule set digest steps in order and keeps a trace of each."""

    steps: list[RegionalRuleSetDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalRuleSetDigest) -> float:
        current = item.weighted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalRuleSetDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_rule_set_digest_engine(flags: Registry) -> RegionalRuleSetDigestEngine:
    return RegionalRuleSetDigestEngine(
        steps=[TieredRegionalRuleSetDigestAdjuster(bounds=[3201.0, 4515.0, 5838.0], rates=[0.92, 0.91, 1.14]), FlaggedRegionalRuleSetDigestAdjuster(flags=flags, flag="regional-rule-set-digest-global", percent=-2.8), RegionalRuleSetDigestDurationMinutesOffsetAdjuster(weight=1.06), PercentRegionalRuleSetDigestAdjuster(percent=24.1), NameRegionalRuleSetDigestAdjuster(factors={"central": 1.14})],
        trace=[],
        floor=0.5,
        ceiling=33648.4,
    )


@dataclass
class RegionalRuleSetDigestReport:
    """Totals of regional rule set digests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_regional_rule_set_digest_report(
    title: str,
    items: list[RegionalRuleSetDigest],
    clock: Clock,
) -> RegionalRuleSetDigestReport:
    groups: dict[str, list[RegionalRuleSetDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalRuleSetDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return RegionalRuleSetDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalRuleSetDigestManager:
    """Moves regional rule set digests through their life cycle and keeps a journal of what it did."""

    store: RegionalRuleSetDigestStore
    validator: RegionalRuleSetDigestValidator
    clock: Clock
    journal: list[str]
    engine: RegionalRuleSetDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional rule set digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalRuleSetDigestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional rule set digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalRuleSetDigestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional rule set digest {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_rule_set_digest_manager(
    store: RegionalRuleSetDigestStore,
    clock: Clock,
    flags: Registry,
) -> RegionalRuleSetDigestManager:
    return RegionalRuleSetDigestManager(
        store=store,
        validator=default_regional_rule_set_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_rule_set_digest_engine(flags),
    )


def regional_rule_set_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def regional_rule_set_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89675.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89675.0:
            break
        spent += amount
        accepted += 1
    return accepted
