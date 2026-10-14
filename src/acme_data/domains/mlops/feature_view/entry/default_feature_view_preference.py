"""Default feature view preferences: the record, its validation rules, stores, calculation, views, reports, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultFeatureViewPreferenceStatus(StrEnum):
    """Where a default feature view preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultFeatureViewPreference:
    """A default feature view preference as the feature view team keeps it."""

    code: str
    name: str
    accuracy: float
    region: str
    pinned: bool
    status: DefaultFeatureViewPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultFeatureViewPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultFeatureViewPreferenceStatus) -> bool:
        match self.status:
            case DefaultFeatureViewPreferenceStatus.CREATED:
                match next_:
                    case DefaultFeatureViewPreferenceStatus.PUBLISHED | DefaultFeatureViewPreferenceStatus.RETIRED:
                        return True
                return False
            case DefaultFeatureViewPreferenceStatus.VALIDATED:
                return next_ == DefaultFeatureViewPreferenceStatus.PUBLISHED or next_ == DefaultFeatureViewPreferenceStatus.RETIRED
            case DefaultFeatureViewPreferenceStatus.PUBLISHED:
                match next_:
                    case DefaultFeatureViewPreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultFeatureViewPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default feature view preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> DefaultFeatureViewPreference:
        return DefaultFeatureViewPreference(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            region=self.region,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_feature_view_preference(code: str, name: str) -> DefaultFeatureViewPreference:
    """Starts a default feature view preference in status created."""
    return DefaultFeatureViewPreference(
        code=code,
        name=name,
        accuracy=0.0,
        region="",
        pinned=False,
        status=DefaultFeatureViewPreferenceStatus.CREATED,
    )


class DefaultFeatureViewPreferenceRule(Protocol):
    """A rule a default feature view preference must pass. Check returns its problems, or none."""

    def check(self, item: DefaultFeatureViewPreference) -> list[str]: ...


@dataclass
class DefaultFeatureViewPreferenceRequiredNameRule:
    message: str

    def check(self, item: DefaultFeatureViewPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultFeatureViewPreferenceRequiredRegionRule:
    message: str

    def check(self, item: DefaultFeatureViewPreference) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultFeatureViewPreferenceRequiredCodeRule:
    message: str

    def check(self, item: DefaultFeatureViewPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultFeatureViewPreferenceValidator:
    """Runs every rule of a default feature view preference."""

    rules: list[DefaultFeatureViewPreferenceRule]

    def validate(self, item: DefaultFeatureViewPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultFeatureViewPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultFeatureViewPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_feature_view_preference_validator() -> DefaultFeatureViewPreferenceValidator:
    return DefaultFeatureViewPreferenceValidator(
        rules=[DefaultFeatureViewPreferenceRequiredNameRule(message="default feature view preference needs a value"), DefaultFeatureViewPreferenceRequiredRegionRule(message="default feature view preference needs an entry"), DefaultFeatureViewPreferenceRequiredCodeRule(message="default feature view preference needs an entry")],
    )


class DefaultFeatureViewPreferenceStore(Protocol):
    """Keeps default feature view preferences by code."""

    def find(self, code: str) -> DefaultFeatureViewPreference | None: ...

    def save(self, item: DefaultFeatureViewPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultFeatureViewPreference]: ...


@dataclass
class MemoryDefaultFeatureViewPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultFeatureViewPreference]
    order: list[str]

    def find(self, code: str) -> DefaultFeatureViewPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultFeatureViewPreference) -> None:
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

    def list(self) -> list[DefaultFeatureViewPreference]:
        out: list[DefaultFeatureViewPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_feature_view_preference_store() -> DefaultFeatureViewPreferenceStore:
    return MemoryDefaultFeatureViewPreferenceStore(items={}, order=[])


@dataclass
class CachedDefaultFeatureViewPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultFeatureViewPreferenceStore
    entries: dict[str, DefaultFeatureViewPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultFeatureViewPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultFeatureViewPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultFeatureViewPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultFeatureViewPreference]:
        return self.inner.list()


def new_cached_default_feature_view_preference_store(
    inner: MemoryDefaultFeatureViewPreferenceStore,
    ttl: int,
    clock: Clock,
) -> DefaultFeatureViewPreferenceStore:
    return CachedDefaultFeatureViewPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultFeatureViewPreferenceQuery:
    """Selects default feature view preferences. Empty fields match all."""

    region: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultFeatureViewPreference) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultFeatureViewPreference]) -> list[DefaultFeatureViewPreference]:
        matched: list[DefaultFeatureViewPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_feature_view_preferences(
    store: DefaultFeatureViewPreferenceStore,
    query: DefaultFeatureViewPreferenceQuery,
) -> list[DefaultFeatureViewPreference]:
    return query.apply(store.list())


class DefaultFeatureViewPreferenceFactor(Protocol):
    """One step of the default feature view preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultFeatureViewPreference, value: float) -> float: ...


@dataclass
class PercentDefaultFeatureViewPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultFeatureViewPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultFeatureViewPreferenceAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: DefaultFeatureViewPreference, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class FlaggedDefaultFeatureViewPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultFeatureViewPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultFeatureViewPreferenceEngine:
    """Runs the default feature view preference steps in order and keeps a trace of each."""

    steps: list[DefaultFeatureViewPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultFeatureViewPreference) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultFeatureViewPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_feature_view_preference_engine(flags: Registry) -> DefaultFeatureViewPreferenceEngine:
    return DefaultFeatureViewPreferenceEngine(
        steps=[PercentDefaultFeatureViewPreferenceAdjuster(percent=23.6), DefaultFeatureViewPreferenceAccuracyOffsetAdjuster(weight=1.67), FlaggedDefaultFeatureViewPreferenceAdjuster(flags=flags, flag="default-feature-view-preference-fallback", percent=-4.3)],
        trace=[],
        floor=3.3,
        ceiling=37465.4,
    )


@dataclass
class DefaultFeatureViewPreferenceView:
    """How screens and exports show a default feature view preference."""

    code_text: str
    name: str
    accuracy: str
    region: str
    pinned_text: str
    status_label: str


def to_default_feature_view_preference_view(item: DefaultFeatureViewPreference) -> DefaultFeatureViewPreferenceView:
    return DefaultFeatureViewPreferenceView(
        code_text=truncate(item.code, 64),
        name=truncate(item.name, 40),
        accuracy=format(item.accuracy, ".2f"),
        region=item.region,
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_default_feature_view_preference_views(
    items: list[DefaultFeatureViewPreference],
) -> list[DefaultFeatureViewPreferenceView]:
    views: list[DefaultFeatureViewPreferenceView] = []
    for item in items:
        views.append(to_default_feature_view_preference_view(item))
    return views


def sum_default_feature_view_preference_view(view: DefaultFeatureViewPreferenceView) -> float:
    parsed_accuracy = float(view.accuracy)
    return parsed_accuracy


@dataclass
class DefaultFeatureViewPreferenceReport:
    """Totals of default feature view preferences by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_default_feature_view_preference_report(
    title: str,
    items: list[DefaultFeatureViewPreference],
    clock: Clock,
) -> DefaultFeatureViewPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultFeatureViewPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_default_feature_view_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-feature-view-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def default_feature_view_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_feature_view_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
