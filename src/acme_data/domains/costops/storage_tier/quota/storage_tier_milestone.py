"""Storage tier milestones: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StorageTierMilestoneStatus(StrEnum):
    """Where a storage tier milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StorageTierMilestone:
    """A storage tier milestone. Its code is unique within a tenant."""

    code: str
    name: str
    notes: str
    tags: list[str]
    archived: bool
    score: float
    status: StorageTierMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StorageTierMilestoneStatus) -> bool:
        match self.status:
            case StorageTierMilestoneStatus.REQUESTED:
                match next_:
                    case StorageTierMilestoneStatus.GRANTED | StorageTierMilestoneStatus.EXPIRED:
                        return True
                return False
            case StorageTierMilestoneStatus.GRANTED:
                return next_ == StorageTierMilestoneStatus.REVOKED or next_ == StorageTierMilestoneStatus.EXPIRED
            case StorageTierMilestoneStatus.REVOKED:
                match next_:
                    case StorageTierMilestoneStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> StorageTierMilestone:
        return StorageTierMilestone(
            code=self.code,
            name=self.name,
            notes=self.notes,
            tags=self.tags,
            archived=self.archived,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_storage_tier_milestone(code: str, name: str) -> StorageTierMilestone:
    """Starts a storage tier milestone in status requested."""
    return StorageTierMilestone(
        code=code,
        name=name,
        notes="",
        tags=[],
        archived=False,
        score=0.0,
        status=StorageTierMilestoneStatus.REQUESTED,
    )


class StorageTierMilestoneRule(Protocol):
    """A rule a storage tier milestone must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierMilestone) -> list[str]: ...


@dataclass
class StorageTierMilestoneRequiredNotesRule:
    message: str

    def check(self, item: StorageTierMilestone) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierMilestoneScoreRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierMilestone) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierMilestoneRequiredCodeRule:
    message: str

    def check(self, item: StorageTierMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierMilestoneValidator:
    """Runs every rule of a storage tier milestone."""

    rules: list[StorageTierMilestoneRule]

    def validate(self, item: StorageTierMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_milestone_validator() -> StorageTierMilestoneValidator:
    return StorageTierMilestoneValidator(
        rules=[StorageTierMilestoneRequiredNotesRule(message="storage tier milestone needs a value"), StorageTierMilestoneScoreRangeRule(min=5.2, max=3447.4), StorageTierMilestoneRequiredCodeRule(message="storage tier milestone needs a value"), StorageTierMilestoneCodePrefixRule(prefix="X")],
    )


class StorageTierMilestoneStore(Protocol):
    """Keeps storage tier milestones by code."""

    def find(self, code: str) -> StorageTierMilestone | None: ...

    def save(self, item: StorageTierMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierMilestone]: ...


@dataclass
class MemoryStorageTierMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierMilestone]
    order: list[str]

    def find(self, code: str) -> StorageTierMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierMilestone) -> None:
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

    def list(self) -> list[StorageTierMilestone]:
        out: list[StorageTierMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_milestone_store() -> StorageTierMilestoneStore:
    return MemoryStorageTierMilestoneStore(items={}, order=[])


@dataclass
class CachedStorageTierMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierMilestoneStore
    entries: dict[str, StorageTierMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierMilestone]:
        return self.inner.list()


def new_cached_storage_tier_milestone_store(
    inner: MemoryStorageTierMilestoneStore,
    ttl: int,
    clock: Clock,
) -> StorageTierMilestoneStore:
    return CachedStorageTierMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierMilestoneQuery:
    """Selects storage tier milestones. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierMilestone]) -> list[StorageTierMilestone]:
        matched: list[StorageTierMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_milestones(
    store: StorageTierMilestoneStore,
    query: StorageTierMilestoneQuery,
) -> list[StorageTierMilestone]:
    return query.apply(store.list())


class StorageTierMilestoneFactor(Protocol):
    """One step of the storage tier milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierMilestone, value: float) -> float: ...


@dataclass
class FlaggedStorageTierMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StorageTierMilestoneScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: StorageTierMilestone, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentStorageTierMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStorageTierMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStorageTierMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierMilestoneEngine:
    """Runs the storage tier milestone steps in order and keeps a trace of each."""

    steps: list[StorageTierMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StorageTierMilestone) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_storage_tier_milestone_engine(flags: Registry) -> StorageTierMilestoneEngine:
    return StorageTierMilestoneEngine(
        steps=[FlaggedStorageTierMilestoneAdjuster(flags=flags, flag="storage-tier-milestone-primary", percent=4.8), StorageTierMilestoneScoreOffsetAdjuster(weight=1.53), PercentStorageTierMilestoneAdjuster(percent=18.2), MinimumStorageTierMilestoneAdjuster(minimum=47.5), TieredStorageTierMilestoneAdjuster(bounds=[926.0, 1541.0, 5376.0], rates=[0.91, 0.8, 0.81])],
        trace=[],
        floor=2.9,
        ceiling=19557.0,
    )


@dataclass
class StorageTierMilestoneView:
    """How screens and exports show a storage tier milestone."""

    code: str
    name: str
    notes: str
    archived: str
    score: str
    status_label: str


def to_storage_tier_milestone_view(item: StorageTierMilestone) -> StorageTierMilestoneView:
    return StorageTierMilestoneView(
        code=truncate(item.code, 120),
        name=item.name,
        notes=truncate(item.notes, 120),
        archived=f"{item.archived}",
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_milestone_views(items: list[StorageTierMilestone]) -> list[StorageTierMilestoneView]:
    views: list[StorageTierMilestoneView] = []
    for item in items:
        views.append(to_storage_tier_milestone_view(item))
    return views


def sum_storage_tier_milestone_view(view: StorageTierMilestoneView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def classify_storage_tier_milestone(score: float) -> str:
    """Names the band a storage tier milestone score falls in."""
    if score < 42.5:
        return "low"
    if score < 47.6:
        return "elevated"
    if score < 77.7:
        return "ok"
    return "high"


def storage_tier_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_storage_tier_milestone_code(code: str) -> str:
    """Puts a storage tier milestone code in its canonical STM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STM-"):
        return clean
    return f"STM-{clean.replace(' ', '-')}"


def storage_tier_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
