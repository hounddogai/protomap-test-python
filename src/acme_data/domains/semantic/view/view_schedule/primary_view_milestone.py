"""Primary view milestones: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryViewMilestoneStatus(StrEnum):
    """Where a primary view milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryViewMilestone:
    """A primary view milestone. Its code is unique within a tenant."""

    code: str
    name: str
    tags: list[str]
    revision: int
    visible: bool
    status: PrimaryViewMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryViewMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryViewMilestoneStatus) -> bool:
        match self.status:
            case PrimaryViewMilestoneStatus.NEW:
                return next_ == PrimaryViewMilestoneStatus.FAILED
            case PrimaryViewMilestoneStatus.QUEUED:
                return next_ == PrimaryViewMilestoneStatus.FAILED
            case PrimaryViewMilestoneStatus.RUNNING:
                match next_:
                    case PrimaryViewMilestoneStatus.DONE | PrimaryViewMilestoneStatus.FAILED:
                        return True
                return False
            case PrimaryViewMilestoneStatus.DONE:
                return next_ == PrimaryViewMilestoneStatus.FAILED
        return False

    def move_to(self, next_: PrimaryViewMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary view milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> PrimaryViewMilestone:
        return PrimaryViewMilestone(
            code=self.code,
            name=self.name,
            tags=self.tags,
            revision=self.revision,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_view_milestone(code: str, name: str) -> PrimaryViewMilestone:
    """Starts a primary view milestone in status new."""
    return PrimaryViewMilestone(
        code=code,
        name=name,
        tags=[],
        revision=0,
        visible=False,
        status=PrimaryViewMilestoneStatus.NEW,
    )


class PrimaryViewMilestoneRule(Protocol):
    """A rule a primary view milestone must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryViewMilestone) -> list[str]: ...


@dataclass
class PrimaryViewMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryViewMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryViewMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryViewMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class PrimaryViewMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryViewMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryViewMilestoneRequiredNameRule:
    message: str

    def check(self, item: PrimaryViewMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryViewMilestoneValidator:
    """Runs every rule of a primary view milestone."""

    rules: list[PrimaryViewMilestoneRule]

    def validate(self, item: PrimaryViewMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryViewMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryViewMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_view_milestone_validator() -> PrimaryViewMilestoneValidator:
    return PrimaryViewMilestoneValidator(
        rules=[PrimaryViewMilestoneCodeLengthRule(max_length=3600), PrimaryViewMilestoneAllowedCodeRule(allowed=["rolling", "legacy", "scheduled"]), PrimaryViewMilestoneCodePrefixRule(prefix="REF"), PrimaryViewMilestoneRequiredNameRule(message="primary view milestone needs this field")],
    )


class PrimaryViewMilestoneStore(Protocol):
    """Keeps primary view milestones by code."""

    def find(self, code: str) -> PrimaryViewMilestone | None: ...

    def save(self, item: PrimaryViewMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryViewMilestone]: ...


@dataclass
class MemoryPrimaryViewMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryViewMilestone]
    order: list[str]

    def find(self, code: str) -> PrimaryViewMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryViewMilestone) -> None:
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

    def list(self) -> list[PrimaryViewMilestone]:
        out: list[PrimaryViewMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_view_milestone_store() -> PrimaryViewMilestoneStore:
    return MemoryPrimaryViewMilestoneStore(items={}, order=[])


@dataclass
class CachedPrimaryViewMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryViewMilestoneStore
    entries: dict[str, PrimaryViewMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryViewMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryViewMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryViewMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryViewMilestone]:
        return self.inner.list()


def new_cached_primary_view_milestone_store(
    inner: MemoryPrimaryViewMilestoneStore,
    ttl: int,
    clock: Clock,
) -> PrimaryViewMilestoneStore:
    return CachedPrimaryViewMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryViewMilestoneQuery:
    """Selects primary view milestones. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryViewMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryViewMilestone]) -> list[PrimaryViewMilestone]:
        matched: list[PrimaryViewMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_view_milestones(
    store: PrimaryViewMilestoneStore,
    query: PrimaryViewMilestoneQuery,
) -> list[PrimaryViewMilestone]:
    return query.apply(store.list())


class PrimaryViewMilestoneModifier(Protocol):
    """One step of the primary view milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryViewMilestone, value: float) -> float: ...


@dataclass
class RoundingPrimaryViewMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryViewMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPrimaryViewMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryViewMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPrimaryViewMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryViewMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryViewMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryViewMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NamePrimaryViewMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimaryViewMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryViewMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryViewMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryViewMilestoneEngine:
    """Runs the primary view milestone steps in order and keeps a trace of each."""

    steps: list[PrimaryViewMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryViewMilestone) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryViewMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_view_milestone_engine(flags: Registry) -> PrimaryViewMilestoneEngine:
    return PrimaryViewMilestoneEngine(
        steps=[RoundingPrimaryViewMilestoneAdjuster(step=5.0), CapPrimaryViewMilestoneAdjuster(cap=40816.0), PercentPrimaryViewMilestoneAdjuster(percent=-24.8), MinimumPrimaryViewMilestoneAdjuster(minimum=7.4), NamePrimaryViewMilestoneAdjuster(factors={"south": 0.73, "online": 0.89, "retail": 0.72}), FlaggedPrimaryViewMilestoneAdjuster(flags=flags, flag="primary-view-milestone-tiered", percent=6.5)],
        trace=[],
        floor=0.8,
        ceiling=30761.8,
    )


@dataclass
class PrimaryViewMilestoneView:
    """How screens and exports show a primary view milestone."""

    code: str
    name: str
    revision_text: str
    visible_text: str
    status_label: str


def to_primary_view_milestone_view(item: PrimaryViewMilestone) -> PrimaryViewMilestoneView:
    return PrimaryViewMilestoneView(
        code=item.code,
        name=truncate(item.name, 64),
        revision_text=str(item.revision),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_primary_view_milestone_views(items: list[PrimaryViewMilestone]) -> list[PrimaryViewMilestoneView]:
    views: list[PrimaryViewMilestoneView] = []
    for item in items:
        views.append(to_primary_view_milestone_view(item))
    return views


def sum_primary_view_milestone_view(view: PrimaryViewMilestoneView) -> float:
    parsed_revision = int(view.revision_text)
    return float(parsed_revision)


def primary_view_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_view_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def primary_view_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
