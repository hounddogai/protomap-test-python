"""Seasonal metric profiles: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SeasonalMetricProfileStatus(StrEnum):
    """Where a seasonal metric profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalMetricProfile:
    """One seasonal metric profile, with what the planners need to act on it."""

    code: str
    title: str
    source: str
    retries: int
    unit: str
    status: SeasonalMetricProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMetricProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMetricProfileStatus) -> bool:
        match self.status:
            case SeasonalMetricProfileStatus.DRAFT:
                return next_ == SeasonalMetricProfileStatus.CLOSED
            case SeasonalMetricProfileStatus.PENDING:
                return next_ == SeasonalMetricProfileStatus.SUSPENDED
            case SeasonalMetricProfileStatus.ACTIVE:
                return next_ == SeasonalMetricProfileStatus.SUSPENDED
            case SeasonalMetricProfileStatus.SUSPENDED:
                match next_:
                    case SeasonalMetricProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalMetricProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal metric profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal metric profile'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> SeasonalMetricProfile:
        return SeasonalMetricProfile(
            code=self.code,
            title=self.title,
            source=self.source,
            retries=self.retries,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_metric_profile(code: str, title: str) -> SeasonalMetricProfile:
    """Starts a seasonal metric profile in status draft."""
    return SeasonalMetricProfile(
        code=code,
        title=title,
        source="",
        retries=0,
        unit="",
        status=SeasonalMetricProfileStatus.DRAFT,
    )


class SeasonalMetricProfileRule(Protocol):
    """A rule a seasonal metric profile must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMetricProfile) -> list[str]: ...


@dataclass
class SeasonalMetricProfileRequiredTitleRule:
    message: str

    def check(self, item: SeasonalMetricProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMetricProfileRetriesRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMetricProfile) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class SeasonalMetricProfileRequiredSourceRule:
    message: str

    def check(self, item: SeasonalMetricProfile) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMetricProfileCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalMetricProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalMetricProfileRequiredCodeRule:
    message: str

    def check(self, item: SeasonalMetricProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMetricProfileValidator:
    """Runs every rule of a seasonal metric profile."""

    rules: list[SeasonalMetricProfileRule]

    def validate(self, item: SeasonalMetricProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalMetricProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMetricProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_metric_profile_validator() -> SeasonalMetricProfileValidator:
    return SeasonalMetricProfileValidator(
        rules=[SeasonalMetricProfileRequiredTitleRule(message="seasonal metric profile needs an entry"), SeasonalMetricProfileRetriesRangeRule(min=1000, max=86400), SeasonalMetricProfileRequiredSourceRule(message="seasonal metric profile needs this field"), SeasonalMetricProfileCodePrefixRule(prefix="OPS"), SeasonalMetricProfileRequiredCodeRule(message="seasonal metric profile needs this field")],
    )


class SeasonalMetricProfileStore(Protocol):
    """Keeps seasonal metric profiles by code."""

    def find(self, code: str) -> SeasonalMetricProfile | None: ...

    def save(self, item: SeasonalMetricProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMetricProfile]: ...


@dataclass
class MemorySeasonalMetricProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMetricProfile]
    order: list[str]

    def find(self, code: str) -> SeasonalMetricProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMetricProfile) -> None:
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

    def list(self) -> list[SeasonalMetricProfile]:
        out: list[SeasonalMetricProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_metric_profile_store() -> SeasonalMetricProfileStore:
    return MemorySeasonalMetricProfileStore(items={}, order=[])


@dataclass
class CachedSeasonalMetricProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMetricProfileStore
    entries: dict[str, SeasonalMetricProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMetricProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMetricProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMetricProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMetricProfile]:
        return self.inner.list()


def new_cached_seasonal_metric_profile_store(
    inner: MemorySeasonalMetricProfileStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMetricProfileStore:
    return CachedSeasonalMetricProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMetricProfileQuery:
    """Selects seasonal metric profiles. Empty fields match all."""

    source: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMetricProfile) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMetricProfile]) -> list[SeasonalMetricProfile]:
        matched: list[SeasonalMetricProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_metric_profiles(
    store: SeasonalMetricProfileStore,
    query: SeasonalMetricProfileQuery,
) -> list[SeasonalMetricProfile]:
    return query.apply(store.list())


class SeasonalMetricProfileFactor(Protocol):
    """One step of the seasonal metric profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMetricProfile, value: float) -> float: ...


@dataclass
class SeasonalMetricProfileRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: SeasonalMetricProfile, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class SourceSeasonalMetricProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SeasonalMetricProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalMetricProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalMetricProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalMetricProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalMetricProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalMetricProfileEngine:
    """Runs the seasonal metric profile steps in order and keeps a trace of each."""

    steps: list[SeasonalMetricProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalMetricProfile) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[SeasonalMetricProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_metric_profile_engine() -> SeasonalMetricProfileEngine:
    return SeasonalMetricProfileEngine(
        steps=[SeasonalMetricProfileRetriesOffsetAdjuster(weight=0.49), SourceSeasonalMetricProfileAdjuster(factors={"online": 1.14, "west": 0.99, "south": 1.34}), MinimumSeasonalMetricProfileAdjuster(minimum=4.2), TieredSeasonalMetricProfileAdjuster(bounds=[4756.0, 7774.0, 8791.0, 9765.0], rates=[1.06, 1.15, 1.18, 1.15])],
        trace=[],
        floor=2.2,
        ceiling=20420.4,
    )


@dataclass
class SeasonalMetricProfileView:
    """How screens and exports show a seasonal metric profile."""

    code: str
    title: str
    source: str
    retries: str
    unit: str
    status_label: str


def to_seasonal_metric_profile_view(item: SeasonalMetricProfile) -> SeasonalMetricProfileView:
    return SeasonalMetricProfileView(
        code=item.code,
        title=item.title,
        source=item.source,
        retries=str(item.retries),
        unit=truncate(item.unit, 120),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_metric_profile_views(items: list[SeasonalMetricProfile]) -> list[SeasonalMetricProfileView]:
    views: list[SeasonalMetricProfileView] = []
    for item in items:
        views.append(to_seasonal_metric_profile_view(item))
    return views


def sum_seasonal_metric_profile_view(view: SeasonalMetricProfileView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


def seasonal_metric_profile_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_seasonal_metric_profile(score: float) -> str:
    """Names the band a seasonal metric profile score falls in."""
    if score < 57.2:
        return "high"
    if score < 79.4:
        return "minimal"
    return "low"


def normalize_seasonal_metric_profile_code(code: str) -> str:
    """Puts a seasonal metric profile code in its canonical SMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMP-"):
        return clean
    return f"SMP-{clean.replace(' ', '-')}"
