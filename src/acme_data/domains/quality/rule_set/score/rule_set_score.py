"""Rule set scores: the record, its validation rules, stores, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.draft.check_run_notice import CheckRunNotice
from acme_data.domains.quality.check_run.draft.check_run_plan import normalize_check_run_plan_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RuleSetScoreStatus(StrEnum):
    """Where a rule set score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RuleSetScore:
    """A rule set score. Its code is unique within a tenant."""

    code: str
    label: str
    sample_rate: float
    drift: float
    rate: float
    margin: float
    status: RuleSetScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RuleSetScoreStatus) -> bool:
        match self.status:
            case RuleSetScoreStatus.IDLE:
                return next_ == RuleSetScoreStatus.READY or next_ == RuleSetScoreStatus.DRAINING
            case RuleSetScoreStatus.WARMING:
                return next_ == RuleSetScoreStatus.READY
            case RuleSetScoreStatus.READY:
                match next_:
                    case RuleSetScoreStatus.DRAINING | RuleSetScoreStatus.STOPPED:
                        return True
                return False
            case RuleSetScoreStatus.DRAINING:
                return next_ == RuleSetScoreStatus.STOPPED
        return False

    def move_to(self, next_: RuleSetScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rule set score'} {self.code}"

    def net_total(self) -> float:
        return round(self.rate + self.drift, 2)

    def copy(self) -> RuleSetScore:
        return RuleSetScore(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            drift=self.drift,
            rate=self.rate,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rule_set_score(code: str, label: str) -> RuleSetScore:
    """Starts a rule set score in status idle."""
    return RuleSetScore(
        code=code,
        label=label,
        sample_rate=0.0,
        drift=0.0,
        rate=0.0,
        margin=0.0,
        status=RuleSetScoreStatus.IDLE,
    )


class RuleSetScoreRule(Protocol):
    """A rule a rule set score must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetScore) -> list[str]: ...


@dataclass
class RuleSetScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RuleSetScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class RuleSetScoreRateRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetScore) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class RuleSetScoreCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetScoreRequiredLabelRule:
    message: str

    def check(self, item: RuleSetScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetScoreMarginRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetScore) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class RuleSetScoreRequiredCodeRule:
    message: str

    def check(self, item: RuleSetScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetScoreValidator:
    """Runs every rule of a rule set score."""

    rules: list[RuleSetScoreRule]

    def validate(self, item: RuleSetScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_score_validator() -> RuleSetScoreValidator:
    return RuleSetScoreValidator(
        rules=[RuleSetScoreAllowedCodeRule(allowed=[]), RuleSetScoreRateRangeRule(min=6.7, max=4243.1), RuleSetScoreCodePrefixRule(prefix="Q"), RuleSetScoreRequiredLabelRule(message="rule set score needs an entry"), RuleSetScoreMarginRangeRule(min=0.5, max=3773.0), RuleSetScoreRequiredCodeRule(message="rule set score needs a value")],
    )


class RuleSetScoreStore(Protocol):
    """Keeps rule set scores by code."""

    def find(self, code: str) -> RuleSetScore | None: ...

    def save(self, item: RuleSetScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetScore]: ...


@dataclass
class MemoryRuleSetScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetScore]
    order: list[str]

    def find(self, code: str) -> RuleSetScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetScore) -> None:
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

    def list(self) -> list[RuleSetScore]:
        out: list[RuleSetScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_score_store() -> RuleSetScoreStore:
    return MemoryRuleSetScoreStore(items={}, order=[])


@dataclass
class CachedRuleSetScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetScoreStore
    entries: dict[str, RuleSetScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetScore]:
        return self.inner.list()


def new_cached_rule_set_score_store(inner: MemoryRuleSetScoreStore, ttl: int, clock: Clock) -> RuleSetScoreStore:
    return CachedRuleSetScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetScoreQuery:
    """Selects rule set scores. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetScore]) -> list[RuleSetScore]:
        matched: list[RuleSetScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_scores(store: RuleSetScoreStore, query: RuleSetScoreQuery) -> list[RuleSetScore]:
    return query.apply(store.list())


class RuleSetScoreFactor(Protocol):
    """One step of the rule set score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetScore, value: float) -> float: ...


@dataclass
class MinimumRuleSetScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRuleSetScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRuleSetScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RuleSetScoreDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: RuleSetScore, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class FlaggedRuleSetScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRuleSetScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RuleSetScoreEngine:
    """Runs the rule set score steps in order and keeps a trace of each."""

    steps: list[RuleSetScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RuleSetScore) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[RuleSetScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rule_set_score_engine(flags: Registry) -> RuleSetScoreEngine:
    return RuleSetScoreEngine(
        steps=[MinimumRuleSetScoreAdjuster(minimum=38.8), CapRuleSetScoreAdjuster(cap=14903.0), RoundingRuleSetScoreAdjuster(step=0.1), RuleSetScoreDriftOffsetAdjuster(weight=0.95), FlaggedRuleSetScoreAdjuster(flags=flags, flag="rule-set-score-rolling", percent=6.9), PercentRuleSetScoreAdjuster(percent=-11.7)],
        trace=[],
        floor=2.6,
        ceiling=90763.5,
    )


@dataclass
class RuleSetScoreReport:
    """Totals of rule set scores by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_rule_set_score_report(title: str, items: list[RuleSetScore], clock: Clock) -> RuleSetScoreReport:
    groups: dict[str, list[RuleSetScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return RuleSetScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_rule_set_score(score: float) -> str:
    """Names the band a rule set score score falls in."""
    if score < 38.3:
        return "watch"
    if score < 43.6:
        return "elevated"
    if score < 44.6:
        return "medium"
    return "ok"


def rule_set_score_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_check_run_notices_for_score(items: list[CheckRunNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_rule_set_scores_from_notice(items: list[CheckRunNotice]) -> list[RuleSetScore]:
    out: list[RuleSetScore] = []
    for item in items:
        derived = new_rule_set_score(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_rule_set_score(item: RuleSetScore) -> str:
    return normalize_check_run_plan_code(item.code)
