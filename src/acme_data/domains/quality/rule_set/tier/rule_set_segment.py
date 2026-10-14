"""Rule set segments: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RuleSetSegmentStatus(StrEnum):
    """Where a rule set segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RuleSetSegment:
    """The record of a rule set segment and its current status."""

    code: str
    title: str
    drift: float
    score: float
    ratio: float
    status: RuleSetSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RuleSetSegmentStatus) -> bool:
        match self.status:
            case RuleSetSegmentStatus.PLANNED:
                return next_ == RuleSetSegmentStatus.SCHEDULED or next_ == RuleSetSegmentStatus.CANCELLED
            case RuleSetSegmentStatus.SCHEDULED:
                return next_ == RuleSetSegmentStatus.IN_PROGRESS or next_ == RuleSetSegmentStatus.CANCELLED
            case RuleSetSegmentStatus.IN_PROGRESS:
                match next_:
                    case RuleSetSegmentStatus.CANCELLED:
                        return True
                return False
            case RuleSetSegmentStatus.COMPLETED:
                return next_ == RuleSetSegmentStatus.CANCELLED
        return False

    def move_to(self, next_: RuleSetSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rule set segment'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.drift - self.score, 2)

    def copy(self) -> RuleSetSegment:
        return RuleSetSegment(
            code=self.code,
            title=self.title,
            drift=self.drift,
            score=self.score,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rule_set_segment(code: str, title: str) -> RuleSetSegment:
    """Starts a rule set segment in status planned."""
    return RuleSetSegment(
        code=code,
        title=title,
        drift=0.0,
        score=0.0,
        ratio=0.0,
        status=RuleSetSegmentStatus.PLANNED,
    )


class RuleSetSegmentRule(Protocol):
    """A rule a rule set segment must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetSegment) -> list[str]: ...


@dataclass
class RuleSetSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RuleSetSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class RuleSetSegmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetSegment) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class RuleSetSegmentRequiredTitleRule:
    message: str

    def check(self, item: RuleSetSegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetSegmentTitleLengthRule:
    max_length: int

    def check(self, item: RuleSetSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetSegmentCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetSegmentValidator:
    """Runs every rule of a rule set segment."""

    rules: list[RuleSetSegmentRule]

    def validate(self, item: RuleSetSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_segment_validator() -> RuleSetSegmentValidator:
    return RuleSetSegmentValidator(
        rules=[RuleSetSegmentAllowedCodeRule(allowed=["legacy"]), RuleSetSegmentScoreRangeRule(min=8.3, max=4763.5), RuleSetSegmentRequiredTitleRule(message="rule set segment needs this field"), RuleSetSegmentTitleLengthRule(max_length=64), RuleSetSegmentCodePrefixRule(prefix="ACM")],
    )


class RuleSetSegmentStore(Protocol):
    """Keeps rule set segments by code."""

    def find(self, code: str) -> RuleSetSegment | None: ...

    def save(self, item: RuleSetSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetSegment]: ...


@dataclass
class MemoryRuleSetSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetSegment]
    order: list[str]

    def find(self, code: str) -> RuleSetSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetSegment) -> None:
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

    def list(self) -> list[RuleSetSegment]:
        out: list[RuleSetSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_segment_store() -> RuleSetSegmentStore:
    return MemoryRuleSetSegmentStore(items={}, order=[])


@dataclass
class CachedRuleSetSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetSegmentStore
    entries: dict[str, RuleSetSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetSegment]:
        return self.inner.list()


def new_cached_rule_set_segment_store(
    inner: MemoryRuleSetSegmentStore,
    ttl: int,
    clock: Clock,
) -> RuleSetSegmentStore:
    return CachedRuleSetSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetSegmentQuery:
    """Selects rule set segments. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetSegment]) -> list[RuleSetSegment]:
        matched: list[RuleSetSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_segments(store: RuleSetSegmentStore, query: RuleSetSegmentQuery) -> list[RuleSetSegment]:
    return query.apply(store.list())


class RuleSetSegmentAdjuster(Protocol):
    """One step of the rule set segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetSegment, value: float) -> float: ...


@dataclass
class MinimumRuleSetSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRuleSetSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRuleSetSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRuleSetSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RuleSetSegmentEngine:
    """Runs the rule set segment steps in order and keeps a trace of each."""

    steps: list[RuleSetSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RuleSetSegment) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rule_set_segment_engine() -> RuleSetSegmentEngine:
    return RuleSetSegmentEngine(
        steps=[MinimumRuleSetSegmentAdjuster(minimum=20.8), RoundingRuleSetSegmentAdjuster(step=5.0), PercentRuleSetSegmentAdjuster(percent=3.5), TieredRuleSetSegmentAdjuster(bounds=[1026.0, 3844.0, 6665.0], rates=[1.08, 0.83, 0.95])],
        trace=[],
        floor=4.1,
        ceiling=81195.2,
    )


@dataclass
class RuleSetSegmentView:
    """How screens and exports show a rule set segment."""

    code: str
    title: str
    drift: str
    score: str
    ratio_text: str
    status_label: str


def to_rule_set_segment_view(item: RuleSetSegment) -> RuleSetSegmentView:
    return RuleSetSegmentView(
        code=item.code,
        title=item.title,
        drift=format(item.drift, ".2f"),
        score=format(item.score, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_segment_views(items: list[RuleSetSegment]) -> list[RuleSetSegmentView]:
    views: list[RuleSetSegmentView] = []
    for item in items:
        views.append(to_rule_set_segment_view(item))
    return views


def sum_rule_set_segment_view(view: RuleSetSegmentView) -> float:
    parsed_drift = float(view.drift)
    parsed_score = float(view.score)
    parsed_ratio = float(view.ratio_text)
    return parsed_drift + parsed_score + parsed_ratio


def rule_set_segment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_rule_set_segment(score: float) -> str:
    """Names the band a rule set segment score falls in."""
    if score < 12.6:
        return "high"
    if score < 41.0:
        return "medium"
    if score < 52.9:
        return "ok"
    if score < 79.3:
        return "low"
    return "elevated"


def probe_rule_set_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
