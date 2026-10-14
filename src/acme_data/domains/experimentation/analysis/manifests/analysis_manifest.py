"""Analysis manifests: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class AnalysisManifestStatus(StrEnum):
    """Where a analysis manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AnalysisManifest:
    """A analysis manifest. Its code is unique within a tenant."""

    code: str
    title: str
    tags: list[str]
    threshold: float
    unit: str
    dataset_id: str
    archived: bool
    category: str
    channel: str
    status: AnalysisManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AnalysisManifestStatus) -> bool:
        match self.status:
            case AnalysisManifestStatus.PLANNED:
                return next_ == AnalysisManifestStatus.IN_PROGRESS or next_ == AnalysisManifestStatus.CANCELLED
            case AnalysisManifestStatus.SCHEDULED:
                return next_ == AnalysisManifestStatus.IN_PROGRESS or next_ == AnalysisManifestStatus.COMPLETED
            case AnalysisManifestStatus.IN_PROGRESS:
                match next_:
                    case AnalysisManifestStatus.COMPLETED | AnalysisManifestStatus.CANCELLED:
                        return True
                return False
            case AnalysisManifestStatus.COMPLETED:
                return next_ == AnalysisManifestStatus.CANCELLED
        return False

    def move_to(self, next_: AnalysisManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'analysis manifest'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> AnalysisManifest:
        return AnalysisManifest(
            code=self.code,
            title=self.title,
            tags=self.tags,
            threshold=self.threshold,
            unit=self.unit,
            dataset_id=self.dataset_id,
            archived=self.archived,
            category=self.category,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_analysis_manifest(code: str, title: str) -> AnalysisManifest:
    """Starts a analysis manifest in status planned."""
    return AnalysisManifest(
        code=code,
        title=title,
        tags=[],
        threshold=0.0,
        unit="",
        dataset_id="",
        archived=False,
        category="",
        channel="",
        status=AnalysisManifestStatus.PLANNED,
    )


class AnalysisManifestRule(Protocol):
    """A rule a analysis manifest must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisManifest) -> list[str]: ...


@dataclass
class AnalysisManifestCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisManifestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisManifest) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class AnalysisManifestRequiredTitleRule:
    message: str

    def check(self, item: AnalysisManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisManifestCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisManifestValidator:
    """Runs every rule of a analysis manifest."""

    rules: list[AnalysisManifestRule]

    def validate(self, item: AnalysisManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_manifest_validator() -> AnalysisManifestValidator:
    return AnalysisManifestValidator(
        rules=[AnalysisManifestCodeLengthRule(max_length=80), AnalysisManifestThresholdRangeRule(min=5.4, max=2058.5), AnalysisManifestRequiredTitleRule(message="analysis manifest needs this field"), AnalysisManifestCodePrefixRule(prefix="Q")],
    )


class AnalysisManifestStore(Protocol):
    """Keeps analysis manifests by code."""

    def find(self, code: str) -> AnalysisManifest | None: ...

    def save(self, item: AnalysisManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisManifest]: ...


@dataclass
class MemoryAnalysisManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisManifest]
    order: list[str]

    def find(self, code: str) -> AnalysisManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisManifest) -> None:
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

    def list(self) -> list[AnalysisManifest]:
        out: list[AnalysisManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_manifest_store() -> AnalysisManifestStore:
    return MemoryAnalysisManifestStore(items={}, order=[])


@dataclass
class CachedAnalysisManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisManifestStore
    entries: dict[str, AnalysisManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisManifest]:
        return self.inner.list()


def new_cached_analysis_manifest_store(
    inner: MemoryAnalysisManifestStore,
    ttl: int,
    clock: Clock,
) -> AnalysisManifestStore:
    return CachedAnalysisManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisManifestQuery:
    """Selects analysis manifests. Empty fields match all."""

    unit: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisManifest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisManifest]) -> list[AnalysisManifest]:
        matched: list[AnalysisManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_manifests(store: AnalysisManifestStore, query: AnalysisManifestQuery) -> list[AnalysisManifest]:
    return query.apply(store.list())


class AnalysisManifestAdjuster(Protocol):
    """One step of the analysis manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisManifest, value: float) -> float: ...


@dataclass
class PercentAnalysisManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitAnalysisManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: AnalysisManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AnalysisManifestThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: AnalysisManifest, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class CapAnalysisManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAnalysisManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAnalysisManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AnalysisManifestEngine:
    """Runs the analysis manifest steps in order and keeps a trace of each."""

    steps: list[AnalysisManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisManifest) -> float:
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

    def evaluate_all(self, items: list[AnalysisManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_manifest_engine() -> AnalysisManifestEngine:
    return AnalysisManifestEngine(
        steps=[PercentAnalysisManifestAdjuster(percent=-16.7), UnitAnalysisManifestAdjuster(factors={"west": 1.26, "east": 0.75, "north": 0.91}), AnalysisManifestThresholdOffsetAdjuster(weight=1.27), CapAnalysisManifestAdjuster(cap=25965.0), TieredAnalysisManifestAdjuster(bounds=[781.0, 1308.0, 5396.0, 7645.0], rates=[0.83, 1.13, 0.93, 1.16]), RoundingAnalysisManifestAdjuster(step=0.1)],
        trace=[],
        floor=2.9,
        ceiling=86874.2,
    )


@dataclass
class AnalysisManifestView:
    """How screens and exports show a analysis manifest."""

    code: str
    title: str
    threshold: str
    unit: str
    dataset_id: str
    archived: str
    category_text: str
    channel_text: str
    status_label: str


def to_analysis_manifest_view(item: AnalysisManifest) -> AnalysisManifestView:
    return AnalysisManifestView(
        code=item.code,
        title=truncate(item.title, 40),
        threshold=format(item.threshold, ".2f"),
        unit=truncate(item.unit, 40),
        dataset_id=truncate(item.dataset_id, 40),
        archived=f"{item.archived}",
        category_text=item.category,
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_analysis_manifest_views(items: list[AnalysisManifest]) -> list[AnalysisManifestView]:
    views: list[AnalysisManifestView] = []
    for item in items:
        views.append(to_analysis_manifest_view(item))
    return views


def sum_analysis_manifest_view(view: AnalysisManifestView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


def merge_analysis_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def analysis_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_analysis_manifest(score: float) -> str:
    """Names the band a analysis manifest score falls in."""
    if score < 9.0:
        return "medium"
    if score < 39.7:
        return "low"
    if score < 47.9:
        return "minimal"
    if score < 61.4:
        return "watch"
    return "ok"
