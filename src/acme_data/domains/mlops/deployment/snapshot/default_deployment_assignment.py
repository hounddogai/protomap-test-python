"""Default deployment assignments: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultDeploymentAssignmentStatus(StrEnum):
    """Where a default deployment assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultDeploymentAssignment:
    """A default deployment assignment. Its code is unique within a tenant."""

    code: str
    title: str
    description: str
    feature_name: str
    created_at: int
    phone: str
    name: str
    notes: str
    timezone: str
    status: DefaultDeploymentAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeploymentAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeploymentAssignmentStatus) -> bool:
        match self.status:
            case DefaultDeploymentAssignmentStatus.IDLE:
                return next_ == DefaultDeploymentAssignmentStatus.WARMING
            case DefaultDeploymentAssignmentStatus.WARMING:
                return next_ == DefaultDeploymentAssignmentStatus.DRAINING
            case DefaultDeploymentAssignmentStatus.READY:
                return next_ == DefaultDeploymentAssignmentStatus.STOPPED
            case DefaultDeploymentAssignmentStatus.DRAINING:
                match next_:
                    case DefaultDeploymentAssignmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDeploymentAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default deployment assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> DefaultDeploymentAssignment:
        return DefaultDeploymentAssignment(
            code=self.code,
            title=self.title,
            description=self.description,
            feature_name=self.feature_name,
            created_at=self.created_at,
            phone=self.phone,
            name=self.name,
            notes=self.notes,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_deployment_assignment(code: str, title: str) -> DefaultDeploymentAssignment:
    """Starts a default deployment assignment in status idle."""
    return DefaultDeploymentAssignment(
        code=code,
        title=title,
        description="",
        feature_name="",
        created_at=0,
        phone="",
        name="",
        notes="",
        timezone="",
        status=DefaultDeploymentAssignmentStatus.IDLE,
    )


class DefaultDeploymentAssignmentRule(Protocol):
    """A rule a default deployment assignment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDeploymentAssignment) -> list[str]: ...


@dataclass
class DefaultDeploymentAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: DefaultDeploymentAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultDeploymentAssignmentRequiredFeatureNameRule:
    message: str

    def check(self, item: DefaultDeploymentAssignment) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeploymentAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: DefaultDeploymentAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeploymentAssignmentDescriptionLengthRule:
    max_length: int

    def check(self, item: DefaultDeploymentAssignment) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeploymentAssignmentValidator:
    """Runs every rule of a default deployment assignment."""

    rules: list[DefaultDeploymentAssignmentRule]

    def validate(self, item: DefaultDeploymentAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultDeploymentAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDeploymentAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_deployment_assignment_validator() -> DefaultDeploymentAssignmentValidator:
    return DefaultDeploymentAssignmentValidator(
        rules=[DefaultDeploymentAssignmentCodePrefixRule(prefix="REF"), DefaultDeploymentAssignmentRequiredFeatureNameRule(message="default deployment assignment needs an entry"), DefaultDeploymentAssignmentCodeLengthRule(max_length=32), DefaultDeploymentAssignmentDescriptionLengthRule(max_length=120)],
    )


class DefaultDeploymentAssignmentStore(Protocol):
    """Keeps default deployment assignments by code."""

    def find(self, code: str) -> DefaultDeploymentAssignment | None: ...

    def save(self, item: DefaultDeploymentAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDeploymentAssignment]: ...


@dataclass
class MemoryDefaultDeploymentAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDeploymentAssignment]
    order: list[str]

    def find(self, code: str) -> DefaultDeploymentAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDeploymentAssignment) -> None:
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

    def list(self) -> list[DefaultDeploymentAssignment]:
        out: list[DefaultDeploymentAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_deployment_assignment_store() -> DefaultDeploymentAssignmentStore:
    return MemoryDefaultDeploymentAssignmentStore(items={}, order=[])


@dataclass
class CachedDefaultDeploymentAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDeploymentAssignmentStore
    entries: dict[str, DefaultDeploymentAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDeploymentAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDeploymentAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDeploymentAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDeploymentAssignment]:
        return self.inner.list()


def new_cached_default_deployment_assignment_store(
    inner: MemoryDefaultDeploymentAssignmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultDeploymentAssignmentStore:
    return CachedDefaultDeploymentAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDeploymentAssignmentQuery:
    """Selects default deployment assignments. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDeploymentAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDeploymentAssignment]) -> list[DefaultDeploymentAssignment]:
        matched: list[DefaultDeploymentAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_deployment_assignments(
    store: DefaultDeploymentAssignmentStore,
    query: DefaultDeploymentAssignmentQuery,
) -> list[DefaultDeploymentAssignment]:
    return query.apply(store.list())


class DefaultDeploymentAssignmentStep(Protocol):
    """One step of the default deployment assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDeploymentAssignment, value: float) -> float: ...


@dataclass
class FlaggedDefaultDeploymentAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultDeploymentAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultDeploymentAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultDeploymentAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultDeploymentAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultDeploymentAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultDeploymentAssignmentEngine:
    """Runs the default deployment assignment steps in order and keeps a trace of each."""

    steps: list[DefaultDeploymentAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultDeploymentAssignment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultDeploymentAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_deployment_assignment_engine(flags: Registry) -> DefaultDeploymentAssignmentEngine:
    return DefaultDeploymentAssignmentEngine(
        steps=[FlaggedDefaultDeploymentAssignmentAdjuster(flags=flags, flag="default-deployment-assignment-tiered", percent=7.3), CapDefaultDeploymentAssignmentAdjuster(cap=24752.0), MinimumDefaultDeploymentAssignmentAdjuster(minimum=32.4)],
        trace=[],
        floor=2.4,
        ceiling=81162.3,
    )


@dataclass
class DefaultDeploymentAssignmentView:
    """How screens and exports show a default deployment assignment."""

    code_text: str
    title: str
    description_text: str
    feature_name: str
    created_at_text: str
    phone_text: str
    name: str
    notes: str
    timezone_text: str
    status_label: str


def to_default_deployment_assignment_view(item: DefaultDeploymentAssignment) -> DefaultDeploymentAssignmentView:
    return DefaultDeploymentAssignmentView(
        code_text=item.code,
        title=item.title,
        description_text=item.description,
        feature_name=truncate(item.feature_name, 40),
        created_at_text=str(item.created_at),
        phone_text=item.phone,
        name=item.name,
        notes=item.notes,
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_default_deployment_assignment_views(
    items: list[DefaultDeploymentAssignment],
) -> list[DefaultDeploymentAssignmentView]:
    views: list[DefaultDeploymentAssignmentView] = []
    for item in items:
        views.append(to_default_deployment_assignment_view(item))
    return views


def sum_default_deployment_assignment_view(view: DefaultDeploymentAssignmentView) -> float:
    parsed_created_at = int(view.created_at_text)
    return float(parsed_created_at)


def probe_default_deployment_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-deployment-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def default_deployment_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54096.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54096.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_default_deployment_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_default_deployment_assignment_code(code: str) -> str:
    """Puts a default deployment assignment code in its canonical DDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DDA-"):
        return clean
    return f"DDA-{clean.replace(' ', '-')}"
