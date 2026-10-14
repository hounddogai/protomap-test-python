"""Analysis assignments: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class AnalysisAssignmentStatus(StrEnum):
    """Where a analysis assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AnalysisAssignment:
    """A analysis assignment. Its code is unique within a tenant."""

    code: str
    title: str
    approved: bool
    external_ref: str
    ends_at: int
    duration_minutes: int
    country: str
    amount: float
    ratio: float
    status: AnalysisAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AnalysisAssignmentStatus) -> bool:
        match self.status:
            case AnalysisAssignmentStatus.PLANNED:
                return next_ == AnalysisAssignmentStatus.IN_PROGRESS or next_ == AnalysisAssignmentStatus.COMPLETED
            case AnalysisAssignmentStatus.SCHEDULED:
                match next_:
                    case AnalysisAssignmentStatus.CANCELLED:
                        return True
                return False
            case AnalysisAssignmentStatus.IN_PROGRESS:
                match next_:
                    case AnalysisAssignmentStatus.COMPLETED | AnalysisAssignmentStatus.CANCELLED:
                        return True
                return False
            case AnalysisAssignmentStatus.COMPLETED:
                match next_:
                    case AnalysisAssignmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_volume(self) -> float:
        return round(float(self.ends_at) - float(self.duration_minutes), 2)

    def copy(self) -> AnalysisAssignment:
        return AnalysisAssignment(
            code=self.code,
            title=self.title,
            approved=self.approved,
            external_ref=self.external_ref,
            ends_at=self.ends_at,
            duration_minutes=self.duration_minutes,
            country=self.country,
            amount=self.amount,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_analysis_assignment(code: str, title: str) -> AnalysisAssignment:
    """Starts a analysis assignment in status planned."""
    return AnalysisAssignment(
        code=code,
        title=title,
        approved=False,
        external_ref="",
        ends_at=0,
        duration_minutes=0,
        country="",
        amount=0.0,
        ratio=0.0,
        status=AnalysisAssignmentStatus.PLANNED,
    )


class AnalysisAssignmentRule(Protocol):
    """A rule a analysis assignment must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisAssignment) -> list[str]: ...


@dataclass
class AnalysisAssignmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisAssignment) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class AnalysisAssignmentRequiredCodeRule:
    message: str

    def check(self, item: AnalysisAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisAssignmentCountryLengthRule:
    max_length: int

    def check(self, item: AnalysisAssignment) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisAssignmentValidator:
    """Runs every rule of a analysis assignment."""

    rules: list[AnalysisAssignmentRule]

    def validate(self, item: AnalysisAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_assignment_validator() -> AnalysisAssignmentValidator:
    return AnalysisAssignmentValidator(
        rules=[AnalysisAssignmentDurationMinutesRangeRule(min=120, max=255), AnalysisAssignmentRequiredCodeRule(message="analysis assignment needs this field"), AnalysisAssignmentCountryLengthRule(max_length=3600)],
    )


class AnalysisAssignmentStore(Protocol):
    """Keeps analysis assignments by code."""

    def find(self, code: str) -> AnalysisAssignment | None: ...

    def save(self, item: AnalysisAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisAssignment]: ...


@dataclass
class MemoryAnalysisAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisAssignment]
    order: list[str]

    def find(self, code: str) -> AnalysisAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisAssignment) -> None:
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

    def list(self) -> list[AnalysisAssignment]:
        out: list[AnalysisAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_assignment_store() -> AnalysisAssignmentStore:
    return MemoryAnalysisAssignmentStore(items={}, order=[])


@dataclass
class CachedAnalysisAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisAssignmentStore
    entries: dict[str, AnalysisAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisAssignment]:
        return self.inner.list()


def new_cached_analysis_assignment_store(
    inner: MemoryAnalysisAssignmentStore,
    ttl: int,
    clock: Clock,
) -> AnalysisAssignmentStore:
    return CachedAnalysisAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AnalysisAssignmentQuery:
    """Selects analysis assignments. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisAssignment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisAssignment]) -> list[AnalysisAssignment]:
        matched: list[AnalysisAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_assignments(
    store: AnalysisAssignmentStore,
    query: AnalysisAssignmentQuery,
) -> list[AnalysisAssignment]:
    return query.apply(store.list())


class AnalysisAssignmentAdjuster(Protocol):
    """One step of the analysis assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisAssignment, value: float) -> float: ...


@dataclass
class RoundingAnalysisAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAnalysisAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAnalysisAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AnalysisAssignmentDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: AnalysisAssignment, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class TieredAnalysisAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAnalysisAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AnalysisAssignmentEngine:
    """Runs the analysis assignment steps in order and keeps a trace of each."""

    steps: list[AnalysisAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AnalysisAssignment) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[AnalysisAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_analysis_assignment_engine(flags: Registry) -> AnalysisAssignmentEngine:
    return AnalysisAssignmentEngine(
        steps=[RoundingAnalysisAssignmentAdjuster(step=5.0), MinimumAnalysisAssignmentAdjuster(minimum=38.3), FlaggedAnalysisAssignmentAdjuster(flags=flags, flag="analysis-assignment-adaptive", percent=-8.3), AnalysisAssignmentDurationMinutesOffsetAdjuster(weight=1.4), TieredAnalysisAssignmentAdjuster(bounds=[770.0, 6056.0, 8455.0], rates=[0.89, 0.88, 0.87]), PercentAnalysisAssignmentAdjuster(percent=14.2)],
        trace=[],
        floor=2.3,
        ceiling=64780.8,
    )


@dataclass
class AnalysisAssignmentView:
    """How screens and exports show a analysis assignment."""

    code: str
    title: str
    approved_text: str
    external_ref_text: str
    ends_at: str
    duration_minutes_text: str
    country: str
    amount: str
    ratio_text: str
    status_label: str


def to_analysis_assignment_view(item: AnalysisAssignment) -> AnalysisAssignmentView:
    return AnalysisAssignmentView(
        code=item.code,
        title=item.title,
        approved_text=f"{item.approved}",
        external_ref_text=item.external_ref,
        ends_at=str(item.ends_at),
        duration_minutes_text=str(item.duration_minutes),
        country=item.country,
        amount=format(item.amount, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_assignment_views(items: list[AnalysisAssignment]) -> list[AnalysisAssignmentView]:
    views: list[AnalysisAssignmentView] = []
    for item in items:
        views.append(to_analysis_assignment_view(item))
    return views


def sum_analysis_assignment_view(view: AnalysisAssignmentView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_amount = float(view.amount)
    return float(parsed_ends_at) + float(parsed_duration_minutes) + parsed_amount


@dataclass
class AnalysisAssignmentService:
    """Moves analysis assignments through their life cycle and keeps a journal of what it did."""

    store: AnalysisAssignmentStore
    validator: AnalysisAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisAssignmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisAssignmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis assignment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_analysis_assignment_service(
    store: AnalysisAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> AnalysisAssignmentService:
    return AnalysisAssignmentService(
        store=store,
        validator=default_analysis_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_assignment_engine(flags),
    )


def analysis_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_analysis_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_analysis_assignment_code(code: str) -> str:
    """Puts a analysis assignment code in its canonical AA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AA-"):
        return clean
    return f"AA-{clean.replace(' ', '-')}"
