"""Primary parameter assignments: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryParameterAssignmentStatus(StrEnum):
    """Where a primary parameter assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryParameterAssignment:
    """A primary parameter assignment. Its code is unique within a tenant."""

    code: str
    name: str
    model_id: str
    dataset_id: str
    contact_email: str
    retries: int
    window_days: int
    status: PrimaryParameterAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryParameterAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryParameterAssignmentStatus) -> bool:
        match self.status:
            case PrimaryParameterAssignmentStatus.DRAFT:
                return next_ == PrimaryParameterAssignmentStatus.PENDING or next_ == PrimaryParameterAssignmentStatus.CLOSED
            case PrimaryParameterAssignmentStatus.PENDING:
                match next_:
                    case PrimaryParameterAssignmentStatus.SUSPENDED | PrimaryParameterAssignmentStatus.CLOSED:
                        return True
                return False
            case PrimaryParameterAssignmentStatus.ACTIVE:
                match next_:
                    case PrimaryParameterAssignmentStatus.SUSPENDED:
                        return True
                return False
            case PrimaryParameterAssignmentStatus.SUSPENDED:
                return next_ == PrimaryParameterAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryParameterAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary parameter assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary parameter assignment'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.window_days) + float(self.retries), 2)

    def copy(self) -> PrimaryParameterAssignment:
        return PrimaryParameterAssignment(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            dataset_id=self.dataset_id,
            contact_email=self.contact_email,
            retries=self.retries,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_parameter_assignment(code: str, name: str) -> PrimaryParameterAssignment:
    """Starts a primary parameter assignment in status draft."""
    return PrimaryParameterAssignment(
        code=code,
        name=name,
        model_id="",
        dataset_id="",
        contact_email="",
        retries=0,
        window_days=0,
        status=PrimaryParameterAssignmentStatus.DRAFT,
    )


class PrimaryParameterAssignmentRule(Protocol):
    """A rule a primary parameter assignment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryParameterAssignment) -> list[str]: ...


@dataclass
class PrimaryParameterAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryParameterAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryParameterAssignmentNameLengthRule:
    max_length: int

    def check(self, item: PrimaryParameterAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryParameterAssignmentRequiredNameRule:
    message: str

    def check(self, item: PrimaryParameterAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryParameterAssignmentValidator:
    """Runs every rule of a primary parameter assignment."""

    rules: list[PrimaryParameterAssignmentRule]

    def validate(self, item: PrimaryParameterAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryParameterAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryParameterAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_parameter_assignment_validator() -> PrimaryParameterAssignmentValidator:
    return PrimaryParameterAssignmentValidator(
        rules=[PrimaryParameterAssignmentCodePrefixRule(prefix="ACM"), PrimaryParameterAssignmentNameLengthRule(max_length=1000), PrimaryParameterAssignmentRequiredNameRule(message="primary parameter assignment needs this field")],
    )


class PrimaryParameterAssignmentStore(Protocol):
    """Keeps primary parameter assignments by code."""

    def find(self, code: str) -> PrimaryParameterAssignment | None: ...

    def save(self, item: PrimaryParameterAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryParameterAssignment]: ...


@dataclass
class MemoryPrimaryParameterAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryParameterAssignment]
    order: list[str]

    def find(self, code: str) -> PrimaryParameterAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryParameterAssignment) -> None:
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

    def list(self) -> list[PrimaryParameterAssignment]:
        out: list[PrimaryParameterAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_parameter_assignment_store() -> PrimaryParameterAssignmentStore:
    return MemoryPrimaryParameterAssignmentStore(items={}, order=[])


@dataclass
class CachedPrimaryParameterAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryParameterAssignmentStore
    entries: dict[str, PrimaryParameterAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryParameterAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryParameterAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryParameterAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryParameterAssignment]:
        return self.inner.list()


def new_cached_primary_parameter_assignment_store(
    inner: MemoryPrimaryParameterAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryParameterAssignmentStore:
    return CachedPrimaryParameterAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryParameterAssignmentQuery:
    """Selects primary parameter assignments. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryParameterAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryParameterAssignment]) -> list[PrimaryParameterAssignment]:
        matched: list[PrimaryParameterAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_parameter_assignments(
    store: PrimaryParameterAssignmentStore,
    query: PrimaryParameterAssignmentQuery,
) -> list[PrimaryParameterAssignment]:
    return query.apply(store.list())


class PrimaryParameterAssignmentModifier(Protocol):
    """One step of the primary parameter assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryParameterAssignment, value: float) -> float: ...


@dataclass
class RoundingPrimaryParameterAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryParameterAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPrimaryParameterAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryParameterAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NamePrimaryParameterAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimaryParameterAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryParameterAssignmentWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: PrimaryParameterAssignment, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class CapPrimaryParameterAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryParameterAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryParameterAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryParameterAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryParameterAssignmentEngine:
    """Runs the primary parameter assignment steps in order and keeps a trace of each."""

    steps: list[PrimaryParameterAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryParameterAssignment) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryParameterAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_parameter_assignment_engine(flags: Registry) -> PrimaryParameterAssignmentEngine:
    return PrimaryParameterAssignmentEngine(
        steps=[RoundingPrimaryParameterAssignmentAdjuster(step=5.0), FlaggedPrimaryParameterAssignmentAdjuster(flags=flags, flag="primary-parameter-assignment-legacy", percent=5.1), NamePrimaryParameterAssignmentAdjuster(factors={"central": 1.32, "east": 0.9}), PrimaryParameterAssignmentWindowDaysOffsetAdjuster(weight=0.56), CapPrimaryParameterAssignmentAdjuster(cap=23470.0), MinimumPrimaryParameterAssignmentAdjuster(minimum=22.3)],
        trace=[],
        floor=5.0,
        ceiling=98648.8,
    )


@dataclass
class PrimaryParameterAssignmentView:
    """How screens and exports show a primary parameter assignment."""

    code: str
    name: str
    model_id_text: str
    dataset_id: str
    contact_email_text: str
    retries: str
    window_days: str
    status_label: str


def to_primary_parameter_assignment_view(item: PrimaryParameterAssignment) -> PrimaryParameterAssignmentView:
    return PrimaryParameterAssignmentView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 80),
        model_id_text=item.model_id,
        dataset_id=item.dataset_id,
        contact_email_text=item.contact_email,
        retries=str(item.retries),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_primary_parameter_assignment_views(
    items: list[PrimaryParameterAssignment],
) -> list[PrimaryParameterAssignmentView]:
    views: list[PrimaryParameterAssignmentView] = []
    for item in items:
        views.append(to_primary_parameter_assignment_view(item))
    return views


def sum_primary_parameter_assignment_view(view: PrimaryParameterAssignmentView) -> float:
    parsed_retries = int(view.retries)
    parsed_window_days = int(view.window_days)
    return float(parsed_retries) + float(parsed_window_days)


@dataclass
class PrimaryParameterAssignmentManager:
    """Moves primary parameter assignments through their life cycle and keeps a journal of what it did."""

    store: PrimaryParameterAssignmentStore
    validator: PrimaryParameterAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryParameterAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary parameter assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryParameterAssignmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary parameter assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryParameterAssignmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary parameter assignment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_primary_parameter_assignment_manager(
    store: PrimaryParameterAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryParameterAssignmentManager:
    return PrimaryParameterAssignmentManager(
        store=store,
        validator=default_primary_parameter_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_parameter_assignment_engine(flags),
    )


def primary_parameter_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def primary_parameter_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
