"""Primary expectation manifests: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryExpectationManifestStatus(StrEnum):
    """Where a primary expectation manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryExpectationManifest:
    """One primary expectation manifest, with what the planners need to act on it."""

    code: str
    title: str
    capacity: int
    weight: float
    score: float
    category: str
    model_id: str
    owner_id: str
    limit: int
    partition: str
    status: PrimaryExpectationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExpectationManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExpectationManifestStatus) -> bool:
        match self.status:
            case PrimaryExpectationManifestStatus.OPEN:
                match next_:
                    case PrimaryExpectationManifestStatus.IN_REVIEW:
                        return True
                return False
            case PrimaryExpectationManifestStatus.IN_REVIEW:
                return next_ == PrimaryExpectationManifestStatus.RESOLVED or next_ == PrimaryExpectationManifestStatus.ARCHIVED
            case PrimaryExpectationManifestStatus.RESOLVED:
                match next_:
                    case PrimaryExpectationManifestStatus.REOPENED | PrimaryExpectationManifestStatus.ARCHIVED:
                        return True
                return False
            case PrimaryExpectationManifestStatus.REOPENED:
                match next_:
                    case PrimaryExpectationManifestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryExpectationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary expectation manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.capacity) - self.weight, 2)

    def copy(self) -> PrimaryExpectationManifest:
        return PrimaryExpectationManifest(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            weight=self.weight,
            score=self.score,
            category=self.category,
            model_id=self.model_id,
            owner_id=self.owner_id,
            limit=self.limit,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_expectation_manifest(code: str, title: str) -> PrimaryExpectationManifest:
    """Starts a primary expectation manifest in status open."""
    return PrimaryExpectationManifest(
        code=code,
        title=title,
        capacity=0,
        weight=0.0,
        score=0.0,
        category="",
        model_id="",
        owner_id="",
        limit=0,
        partition="",
        status=PrimaryExpectationManifestStatus.OPEN,
    )


class PrimaryExpectationManifestRule(Protocol):
    """A rule a primary expectation manifest must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExpectationManifest) -> list[str]: ...


@dataclass
class PrimaryExpectationManifestCategoryLengthRule:
    max_length: int

    def check(self, item: PrimaryExpectationManifest) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExpectationManifestWeightRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryExpectationManifest) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class PrimaryExpectationManifestLimitRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryExpectationManifest) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PrimaryExpectationManifestRequiredTitleRule:
    message: str

    def check(self, item: PrimaryExpectationManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExpectationManifestRequiredCategoryRule:
    message: str

    def check(self, item: PrimaryExpectationManifest) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExpectationManifestScoreRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryExpectationManifest) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryExpectationManifestValidator:
    """Runs every rule of a primary expectation manifest."""

    rules: list[PrimaryExpectationManifestRule]

    def validate(self, item: PrimaryExpectationManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryExpectationManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExpectationManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_expectation_manifest_validator() -> PrimaryExpectationManifestValidator:
    return PrimaryExpectationManifestValidator(
        rules=[PrimaryExpectationManifestCategoryLengthRule(max_length=86400), PrimaryExpectationManifestWeightRangeRule(min=8.9, max=4306.2), PrimaryExpectationManifestLimitRangeRule(min=64, max=86400), PrimaryExpectationManifestRequiredTitleRule(message="primary expectation manifest needs an entry"), PrimaryExpectationManifestRequiredCategoryRule(message="primary expectation manifest needs a value"), PrimaryExpectationManifestScoreRangeRule(min=9.3, max=2129.1)],
    )


class PrimaryExpectationManifestStore(Protocol):
    """Keeps primary expectation manifests by code."""

    def find(self, code: str) -> PrimaryExpectationManifest | None: ...

    def save(self, item: PrimaryExpectationManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExpectationManifest]: ...


@dataclass
class MemoryPrimaryExpectationManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExpectationManifest]
    order: list[str]

    def find(self, code: str) -> PrimaryExpectationManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExpectationManifest) -> None:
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

    def list(self) -> list[PrimaryExpectationManifest]:
        out: list[PrimaryExpectationManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_expectation_manifest_store() -> PrimaryExpectationManifestStore:
    return MemoryPrimaryExpectationManifestStore(items={}, order=[])


@dataclass
class CachedPrimaryExpectationManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExpectationManifestStore
    entries: dict[str, PrimaryExpectationManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExpectationManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExpectationManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExpectationManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExpectationManifest]:
        return self.inner.list()


def new_cached_primary_expectation_manifest_store(
    inner: MemoryPrimaryExpectationManifestStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExpectationManifestStore:
    return CachedPrimaryExpectationManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExpectationManifestQuery:
    """Selects primary expectation manifests. Empty fields match all."""

    category: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExpectationManifest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExpectationManifest]) -> list[PrimaryExpectationManifest]:
        matched: list[PrimaryExpectationManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_expectation_manifests(
    store: PrimaryExpectationManifestStore,
    query: PrimaryExpectationManifestQuery,
) -> list[PrimaryExpectationManifest]:
    return query.apply(store.list())


class PrimaryExpectationManifestStep(Protocol):
    """One step of the primary expectation manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryExpectationManifest, value: float) -> float: ...


@dataclass
class PercentPrimaryExpectationManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryExpectationManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryExpectationManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryExpectationManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPrimaryExpectationManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryExpectationManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryExpectationManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryExpectationManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPrimaryExpectationManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryExpectationManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryExpectationManifestEngine:
    """Runs the primary expectation manifest steps in order and keeps a trace of each."""

    steps: list[PrimaryExpectationManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryExpectationManifest) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryExpectationManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_expectation_manifest_engine(flags: Registry) -> PrimaryExpectationManifestEngine:
    return PrimaryExpectationManifestEngine(
        steps=[PercentPrimaryExpectationManifestAdjuster(percent=-14.3), MinimumPrimaryExpectationManifestAdjuster(minimum=32.1), RoundingPrimaryExpectationManifestAdjuster(step=1.0), TieredPrimaryExpectationManifestAdjuster(bounds=[2633.0, 4447.0], rates=[0.82, 1.1]), FlaggedPrimaryExpectationManifestAdjuster(flags=flags, flag="primary-expectation-manifest-tiered", percent=-9.8)],
        trace=[],
        floor=2.7,
        ceiling=25969.7,
    )


@dataclass
class PrimaryExpectationManifestView:
    """How screens and exports show a primary expectation manifest."""

    code: str
    title: str
    capacity_text: str
    weight: str
    score: str
    category: str
    model_id: str
    owner_id_text: str
    limit: str
    partition: str
    status_label: str


def to_primary_expectation_manifest_view(item: PrimaryExpectationManifest) -> PrimaryExpectationManifestView:
    return PrimaryExpectationManifestView(
        code=item.code,
        title=item.title,
        capacity_text=str(item.capacity),
        weight=format(item.weight, ".2f"),
        score=format(item.score, ".2f"),
        category=item.category,
        model_id=truncate(item.model_id, 80),
        owner_id_text=item.owner_id,
        limit=str(item.limit),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_primary_expectation_manifest_views(
    items: list[PrimaryExpectationManifest],
) -> list[PrimaryExpectationManifestView]:
    views: list[PrimaryExpectationManifestView] = []
    for item in items:
        views.append(to_primary_expectation_manifest_view(item))
    return views


def sum_primary_expectation_manifest_view(view: PrimaryExpectationManifestView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_weight = float(view.weight)
    parsed_score = float(view.score)
    return float(parsed_capacity) + parsed_weight + parsed_score


@dataclass
class PrimaryExpectationManifestReport:
    """Totals of primary expectation manifests by category."""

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


def build_primary_expectation_manifest_report(
    title: str,
    items: list[PrimaryExpectationManifest],
    clock: Clock,
) -> PrimaryExpectationManifestReport:
    groups: dict[str, list[PrimaryExpectationManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryExpectationManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return PrimaryExpectationManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_expectation_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def primary_expectation_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
