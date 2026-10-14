"""Global glossary term milestones: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalGlossaryTermMilestoneStatus(StrEnum):
    """Where a global glossary term milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalGlossaryTermMilestone:
    """A global glossary term milestone. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    source: str
    capacity: int
    ends_at: int
    partition: str
    attempts: int
    created_at: int
    revision: int
    minimum: float
    status: GlobalGlossaryTermMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGlossaryTermMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalGlossaryTermMilestoneStatus) -> bool:
        match self.status:
            case GlobalGlossaryTermMilestoneStatus.OPEN:
                return next_ == GlobalGlossaryTermMilestoneStatus.REOPENED
            case GlobalGlossaryTermMilestoneStatus.IN_REVIEW:
                match next_:
                    case GlobalGlossaryTermMilestoneStatus.RESOLVED:
                        return True
                return False
            case GlobalGlossaryTermMilestoneStatus.RESOLVED:
                return next_ == GlobalGlossaryTermMilestoneStatus.REOPENED or next_ == GlobalGlossaryTermMilestoneStatus.ARCHIVED
            case GlobalGlossaryTermMilestoneStatus.REOPENED:
                return next_ == GlobalGlossaryTermMilestoneStatus.ARCHIVED
        return False

    def move_to(self, next_: GlobalGlossaryTermMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global glossary term milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_total(self) -> float:
        return round(self.budget * float(self.created_at), 2)

    def copy(self) -> GlobalGlossaryTermMilestone:
        return GlobalGlossaryTermMilestone(
            code=self.code,
            name=self.name,
            budget=self.budget,
            source=self.source,
            capacity=self.capacity,
            ends_at=self.ends_at,
            partition=self.partition,
            attempts=self.attempts,
            created_at=self.created_at,
            revision=self.revision,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_glossary_term_milestone(code: str, name: str) -> GlobalGlossaryTermMilestone:
    """Starts a global glossary term milestone in status open."""
    return GlobalGlossaryTermMilestone(
        code=code,
        name=name,
        budget=0.0,
        source="",
        capacity=0,
        ends_at=0,
        partition="",
        attempts=0,
        created_at=0,
        revision=0,
        minimum=0.0,
        status=GlobalGlossaryTermMilestoneStatus.OPEN,
    )


class GlobalGlossaryTermMilestoneRule(Protocol):
    """A rule a global glossary term milestone must pass. Check returns its problems, or none."""

    def check(self, item: GlobalGlossaryTermMilestone) -> list[str]: ...


@dataclass
class GlobalGlossaryTermMilestoneRequiredNameRule:
    message: str

    def check(self, item: GlobalGlossaryTermMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGlossaryTermMilestoneEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalGlossaryTermMilestone) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class GlobalGlossaryTermMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: GlobalGlossaryTermMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalGlossaryTermMilestoneValidator:
    """Runs every rule of a global glossary term milestone."""

    rules: list[GlobalGlossaryTermMilestoneRule]

    def validate(self, item: GlobalGlossaryTermMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalGlossaryTermMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalGlossaryTermMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_glossary_term_milestone_validator() -> GlobalGlossaryTermMilestoneValidator:
    return GlobalGlossaryTermMilestoneValidator(
        rules=[GlobalGlossaryTermMilestoneRequiredNameRule(message="global glossary term milestone needs a value"), GlobalGlossaryTermMilestoneEndsAtRangeRule(min=86400, max=86400), GlobalGlossaryTermMilestoneCodePrefixRule(prefix="REF")],
    )


class GlobalGlossaryTermMilestoneStore(Protocol):
    """Keeps global glossary term milestones by code."""

    def find(self, code: str) -> GlobalGlossaryTermMilestone | None: ...

    def save(self, item: GlobalGlossaryTermMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalGlossaryTermMilestone]: ...


@dataclass
class MemoryGlobalGlossaryTermMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalGlossaryTermMilestone]
    order: list[str]

    def find(self, code: str) -> GlobalGlossaryTermMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalGlossaryTermMilestone) -> None:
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

    def list(self) -> list[GlobalGlossaryTermMilestone]:
        out: list[GlobalGlossaryTermMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_glossary_term_milestone_store() -> GlobalGlossaryTermMilestoneStore:
    return MemoryGlobalGlossaryTermMilestoneStore(items={}, order=[])


@dataclass
class CachedGlobalGlossaryTermMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalGlossaryTermMilestoneStore
    entries: dict[str, GlobalGlossaryTermMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalGlossaryTermMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalGlossaryTermMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalGlossaryTermMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalGlossaryTermMilestone]:
        return self.inner.list()


def new_cached_global_glossary_term_milestone_store(
    inner: MemoryGlobalGlossaryTermMilestoneStore,
    ttl: int,
    clock: Clock,
) -> GlobalGlossaryTermMilestoneStore:
    return CachedGlobalGlossaryTermMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalGlossaryTermMilestoneQuery:
    """Selects global glossary term milestones. Empty fields match all."""

    source: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalGlossaryTermMilestone) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalGlossaryTermMilestone]) -> list[GlobalGlossaryTermMilestone]:
        matched: list[GlobalGlossaryTermMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_glossary_term_milestones(
    store: GlobalGlossaryTermMilestoneStore,
    query: GlobalGlossaryTermMilestoneQuery,
) -> list[GlobalGlossaryTermMilestone]:
    return query.apply(store.list())


class GlobalGlossaryTermMilestoneModifier(Protocol):
    """One step of the global glossary term milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalGlossaryTermMilestone, value: float) -> float: ...


@dataclass
class GlobalGlossaryTermMilestoneEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: GlobalGlossaryTermMilestone, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentGlobalGlossaryTermMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalGlossaryTermMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalGlossaryTermMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalGlossaryTermMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalGlossaryTermMilestoneEngine:
    """Runs the global glossary term milestone steps in order and keeps a trace of each."""

    steps: list[GlobalGlossaryTermMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalGlossaryTermMilestone) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalGlossaryTermMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_glossary_term_milestone_engine() -> GlobalGlossaryTermMilestoneEngine:
    return GlobalGlossaryTermMilestoneEngine(
        steps=[GlobalGlossaryTermMilestoneEndsAtOffsetAdjuster(weight=0.04), PercentGlobalGlossaryTermMilestoneAdjuster(percent=7.3), CapGlobalGlossaryTermMilestoneAdjuster(cap=4025.0)],
        trace=[],
        floor=1.0,
        ceiling=9328.8,
    )


@dataclass
class GlobalGlossaryTermMilestoneView:
    """How screens and exports show a global glossary term milestone."""

    code: str
    name: str
    budget: str
    source: str
    capacity: str
    ends_at: str
    partition: str
    attempts: str
    created_at: str
    revision: str
    minimum_text: str
    status_label: str


def to_global_glossary_term_milestone_view(item: GlobalGlossaryTermMilestone) -> GlobalGlossaryTermMilestoneView:
    return GlobalGlossaryTermMilestoneView(
        code=item.code,
        name=item.name,
        budget=format(item.budget, ".2f"),
        source=item.source,
        capacity=str(item.capacity),
        ends_at=str(item.ends_at),
        partition=item.partition,
        attempts=str(item.attempts),
        created_at=str(item.created_at),
        revision=str(item.revision),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_glossary_term_milestone_views(
    items: list[GlobalGlossaryTermMilestone],
) -> list[GlobalGlossaryTermMilestoneView]:
    views: list[GlobalGlossaryTermMilestoneView] = []
    for item in items:
        views.append(to_global_glossary_term_milestone_view(item))
    return views


def sum_global_glossary_term_milestone_view(view: GlobalGlossaryTermMilestoneView) -> float:
    parsed_budget = float(view.budget)
    parsed_capacity = int(view.capacity)
    parsed_ends_at = int(view.ends_at)
    return parsed_budget + float(parsed_capacity) + float(parsed_ends_at)


def normalize_global_glossary_term_milestone_code(code: str) -> str:
    """Puts a global glossary term milestone code in its canonical GGTM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GGTM-"):
        return clean
    return f"GGTM-{clean.replace(' ', '-')}"


def global_glossary_term_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_global_glossary_term_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-glossary-term-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
