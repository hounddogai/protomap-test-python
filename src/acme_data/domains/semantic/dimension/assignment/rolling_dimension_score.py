"""Rolling dimension scores: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.dimension_metric.seasonal_dimension_metric import (
    SeasonalDimensionMetric,
    seasonal_dimension_metric_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingDimensionScoreStatus(StrEnum):
    """Where a rolling dimension score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingDimensionScore:
    """The record of a rolling dimension score and its current status."""

    code: str
    name: str
    score: float
    drift: float
    region: str
    window_days: int
    watermark: int
    version: int
    cost: float
    description: str
    status: RollingDimensionScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDimensionScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingDimensionScoreStatus) -> bool:
        match self.status:
            case RollingDimensionScoreStatus.OPEN:
                return next_ == RollingDimensionScoreStatus.ARCHIVED
            case RollingDimensionScoreStatus.IN_REVIEW:
                return next_ == RollingDimensionScoreStatus.REOPENED
            case RollingDimensionScoreStatus.RESOLVED:
                return next_ == RollingDimensionScoreStatus.REOPENED or next_ == RollingDimensionScoreStatus.ARCHIVED
            case RollingDimensionScoreStatus.REOPENED:
                match next_:
                    case RollingDimensionScoreStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingDimensionScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling dimension score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(float(self.window_days) * self.drift, 2)

    def copy(self) -> RollingDimensionScore:
        return RollingDimensionScore(
            code=self.code,
            name=self.name,
            score=self.score,
            drift=self.drift,
            region=self.region,
            window_days=self.window_days,
            watermark=self.watermark,
            version=self.version,
            cost=self.cost,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_dimension_score(code: str, name: str) -> RollingDimensionScore:
    """Starts a rolling dimension score in status open."""
    return RollingDimensionScore(
        code=code,
        name=name,
        score=0.0,
        drift=0.0,
        region="",
        window_days=0,
        watermark=0,
        version=0,
        cost=0.0,
        description="",
        status=RollingDimensionScoreStatus.OPEN,
    )


class RollingDimensionScoreRule(Protocol):
    """A rule a rolling dimension score must pass. Check returns its problems, or none."""

    def check(self, item: RollingDimensionScore) -> list[str]: ...


@dataclass
class RollingDimensionScoreDriftRangeRule:
    min: float
    max: float

    def check(self, item: RollingDimensionScore) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingDimensionScoreRegionLengthRule:
    max_length: int

    def check(self, item: RollingDimensionScore) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDimensionScoreWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RollingDimensionScore) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingDimensionScoreRequiredCodeRule:
    message: str

    def check(self, item: RollingDimensionScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDimensionScoreScoreRangeRule:
    min: float
    max: float

    def check(self, item: RollingDimensionScore) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class RollingDimensionScoreValidator:
    """Runs every rule of a rolling dimension score."""

    rules: list[RollingDimensionScoreRule]

    def validate(self, item: RollingDimensionScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingDimensionScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDimensionScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_dimension_score_validator() -> RollingDimensionScoreValidator:
    return RollingDimensionScoreValidator(
        rules=[RollingDimensionScoreDriftRangeRule(min=6.5, max=2698.4), RollingDimensionScoreRegionLengthRule(max_length=32), RollingDimensionScoreWatermarkRangeRule(min=120, max=255), RollingDimensionScoreRequiredCodeRule(message="rolling dimension score needs an entry"), RollingDimensionScoreScoreRangeRule(min=0.4, max=947.8)],
    )


class RollingDimensionScoreStore(Protocol):
    """Keeps rolling dimension scores by code."""

    def find(self, code: str) -> RollingDimensionScore | None: ...

    def save(self, item: RollingDimensionScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDimensionScore]: ...


@dataclass
class MemoryRollingDimensionScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDimensionScore]
    order: list[str]

    def find(self, code: str) -> RollingDimensionScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDimensionScore) -> None:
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

    def list(self) -> list[RollingDimensionScore]:
        out: list[RollingDimensionScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_dimension_score_store() -> RollingDimensionScoreStore:
    return MemoryRollingDimensionScoreStore(items={}, order=[])


@dataclass
class CachedRollingDimensionScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDimensionScoreStore
    entries: dict[str, RollingDimensionScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDimensionScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDimensionScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDimensionScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDimensionScore]:
        return self.inner.list()


def new_cached_rolling_dimension_score_store(
    inner: MemoryRollingDimensionScoreStore,
    ttl: int,
    clock: Clock,
) -> RollingDimensionScoreStore:
    return CachedRollingDimensionScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDimensionScoreQuery:
    """Selects rolling dimension scores. Empty fields match all."""

    region: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDimensionScore) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDimensionScore]) -> list[RollingDimensionScore]:
        matched: list[RollingDimensionScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_dimension_scores(
    store: RollingDimensionScoreStore,
    query: RollingDimensionScoreQuery,
) -> list[RollingDimensionScore]:
    return query.apply(store.list())


class RollingDimensionScoreAdjuster(Protocol):
    """One step of the rolling dimension score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDimensionScore, value: float) -> float: ...


@dataclass
class CapRollingDimensionScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingDimensionScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollingDimensionScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingDimensionScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingDimensionScoreDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: RollingDimensionScore, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class RoundingRollingDimensionScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingDimensionScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRollingDimensionScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingDimensionScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingDimensionScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDimensionScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingDimensionScoreEngine:
    """Runs the rolling dimension score steps in order and keeps a trace of each."""

    steps: list[RollingDimensionScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingDimensionScore) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingDimensionScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_dimension_score_engine(flags: Registry) -> RollingDimensionScoreEngine:
    return RollingDimensionScoreEngine(
        steps=[CapRollingDimensionScoreAdjuster(cap=14894.0), FlaggedRollingDimensionScoreAdjuster(flags=flags, flag="rolling-dimension-score-weighted", percent=10.0), RollingDimensionScoreDriftOffsetAdjuster(weight=1.2), RoundingRollingDimensionScoreAdjuster(step=0.25), TieredRollingDimensionScoreAdjuster(bounds=[5991.0, 6416.0], rates=[0.83, 0.87]), MinimumRollingDimensionScoreAdjuster(minimum=40.6)],
        trace=[],
        floor=4.1,
        ceiling=49239.0,
    )


@dataclass
class RollingDimensionScoreView:
    """How screens and exports show a rolling dimension score."""

    code: str
    name: str
    score_text: str
    drift: str
    region: str
    window_days: str
    watermark: str
    version_text: str
    cost: str
    description: str
    status_label: str


def to_rolling_dimension_score_view(item: RollingDimensionScore) -> RollingDimensionScoreView:
    return RollingDimensionScoreView(
        code=truncate(item.code, 120),
        name=item.name,
        score_text=format(item.score, ".2f"),
        drift=format(item.drift, ".2f"),
        region=item.region,
        window_days=str(item.window_days),
        watermark=str(item.watermark),
        version_text=str(item.version),
        cost=format(item.cost, ".2f"),
        description=truncate(item.description, 120),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_dimension_score_views(items: list[RollingDimensionScore]) -> list[RollingDimensionScoreView]:
    views: list[RollingDimensionScoreView] = []
    for item in items:
        views.append(to_rolling_dimension_score_view(item))
    return views


def sum_rolling_dimension_score_view(view: RollingDimensionScoreView) -> float:
    parsed_score = float(view.score_text)
    parsed_drift = float(view.drift)
    parsed_window_days = int(view.window_days)
    return parsed_score + parsed_drift + float(parsed_window_days)


@dataclass
class RollingDimensionScoreCoordinator:
    """Moves rolling dimension scores through their life cycle and keeps a journal of what it did."""

    store: RollingDimensionScoreStore
    validator: RollingDimensionScoreValidator
    clock: Clock
    journal: list[str]
    engine: RollingDimensionScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dimension score {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingDimensionScoreStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dimension score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingDimensionScoreStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dimension score {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_dimension_score_coordinator(
    store: RollingDimensionScoreStore,
    clock: Clock,
    flags: Registry,
) -> RollingDimensionScoreCoordinator:
    return RollingDimensionScoreCoordinator(
        store=store,
        validator=default_rolling_dimension_score_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_dimension_score_engine(flags),
    )


def rolling_dimension_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def rolling_dimension_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_rolling_dimension_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-dimension-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_rolling_dimension_score(score: float) -> str:
    """Names the band a rolling dimension score score falls in."""
    if score < 16.1:
        return "minimal"
    if score < 67.1:
        return "elevated"
    if score < 67.7:
        return "low"
    if score < 71.9:
        return "medium"
    return "high"


def summarize_seasonal_dimension_metrics_for_score(items: list[SeasonalDimensionMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_rolling_dimension_scores_from_metric(
    items: list[SeasonalDimensionMetric],
) -> list[RollingDimensionScore]:
    out: list[RollingDimensionScore] = []
    for item in items:
        derived = new_rolling_dimension_score(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def rank_rolling_dimension_score(item: RollingDimensionScore) -> str:
    return seasonal_dimension_metric_bucket(item.weighted_value())
