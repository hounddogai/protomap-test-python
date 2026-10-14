"""Shadow assignments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ShadowAssignmentStatus(StrEnum):
    """Where a shadow assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ShadowAssignment:
    """One shadow assignment, with what the planners need to act on it."""

    code: str
    label: str
    rate: float
    feature_name: str
    title: str
    pinned: bool
    capacity: int
    partition: str
    category: str
    status: ShadowAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ShadowAssignmentStatus) -> bool:
        match self.status:
            case ShadowAssignmentStatus.DRAFT:
                match next_:
                    case ShadowAssignmentStatus.PENDING:
                        return True
                return False
            case ShadowAssignmentStatus.PENDING:
                return next_ == ShadowAssignmentStatus.CLOSED
            case ShadowAssignmentStatus.ACTIVE:
                return next_ == ShadowAssignmentStatus.SUSPENDED or next_ == ShadowAssignmentStatus.CLOSED
            case ShadowAssignmentStatus.SUSPENDED:
                return next_ == ShadowAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: ShadowAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(self.rate * float(self.capacity), 2)

    def copy(self) -> ShadowAssignment:
        return ShadowAssignment(
            code=self.code,
            label=self.label,
            rate=self.rate,
            feature_name=self.feature_name,
            title=self.title,
            pinned=self.pinned,
            capacity=self.capacity,
            partition=self.partition,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_shadow_assignment(code: str, label: str) -> ShadowAssignment:
    """Starts a shadow assignment in status draft."""
    return ShadowAssignment(
        code=code,
        label=label,
        rate=0.0,
        feature_name="",
        title="",
        pinned=False,
        capacity=0,
        partition="",
        category="",
        status=ShadowAssignmentStatus.DRAFT,
    )


class ShadowAssignmentRule(Protocol):
    """A rule a shadow assignment must pass. Check returns its problems, or none."""

    def check(self, item: ShadowAssignment) -> list[str]: ...


@dataclass
class ShadowAssignmentRateRangeRule:
    min: float
    max: float

    def check(self, item: ShadowAssignment) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowAssignmentPinnedGuardRule:
    limit: float

    def check(self, item: ShadowAssignment) -> list[str]:
        if item.pinned and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ShadowAssignmentCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ShadowAssignment) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ShadowAssignmentFeatureNameLengthRule:
    max_length: int

    def check(self, item: ShadowAssignment) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: ShadowAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowAssignmentRequiredTitleRule:
    message: str

    def check(self, item: ShadowAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowAssignmentValidator:
    """Runs every rule of a shadow assignment."""

    rules: list[ShadowAssignmentRule]

    def validate(self, item: ShadowAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_assignment_validator() -> ShadowAssignmentValidator:
    return ShadowAssignmentValidator(
        rules=[ShadowAssignmentRateRangeRule(min=7.7, max=1255.7), ShadowAssignmentPinnedGuardRule(limit=4.0), ShadowAssignmentCapacityRangeRule(min=16, max=32), ShadowAssignmentFeatureNameLengthRule(max_length=3600), ShadowAssignmentLabelLengthRule(max_length=120), ShadowAssignmentRequiredTitleRule(message="shadow assignment needs an entry")],
    )


class ShadowAssignmentStore(Protocol):
    """Keeps shadow assignments by code."""

    def find(self, code: str) -> ShadowAssignment | None: ...

    def save(self, item: ShadowAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowAssignment]: ...


@dataclass
class MemoryShadowAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowAssignment]
    order: list[str]

    def find(self, code: str) -> ShadowAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowAssignment) -> None:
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

    def list(self) -> list[ShadowAssignment]:
        out: list[ShadowAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_assignment_store() -> ShadowAssignmentStore:
    return MemoryShadowAssignmentStore(items={}, order=[])


@dataclass
class CachedShadowAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowAssignmentStore
    entries: dict[str, ShadowAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowAssignment]:
        return self.inner.list()


def new_cached_shadow_assignment_store(
    inner: MemoryShadowAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ShadowAssignmentStore:
    return CachedShadowAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowAssignmentQuery:
    """Selects shadow assignments. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowAssignment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowAssignment]) -> list[ShadowAssignment]:
        matched: list[ShadowAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_assignments(store: ShadowAssignmentStore, query: ShadowAssignmentQuery) -> list[ShadowAssignment]:
    return query.apply(store.list())


@dataclass
class ShadowAssignmentView:
    """How screens and exports show a shadow assignment."""

    code_text: str
    label: str
    rate: str
    feature_name: str
    title: str
    pinned: str
    capacity: str
    partition: str
    category_text: str
    status_label: str


def to_shadow_assignment_view(item: ShadowAssignment) -> ShadowAssignmentView:
    return ShadowAssignmentView(
        code_text=item.code,
        label=truncate(item.label, 120),
        rate=format(item.rate, ".2f"),
        feature_name=item.feature_name,
        title=truncate(item.title, 40),
        pinned=f"{item.pinned}",
        capacity=str(item.capacity),
        partition=item.partition,
        category_text=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_shadow_assignment_views(items: list[ShadowAssignment]) -> list[ShadowAssignmentView]:
    views: list[ShadowAssignmentView] = []
    for item in items:
        views.append(to_shadow_assignment_view(item))
    return views


def sum_shadow_assignment_view(view: ShadowAssignmentView) -> float:
    parsed_rate = float(view.rate)
    parsed_capacity = int(view.capacity)
    return parsed_rate + float(parsed_capacity)


@dataclass
class ShadowAssignmentCoordinator:
    """Moves shadow assignments through their life cycle and keeps a journal of what it did."""

    store: ShadowAssignmentStore
    validator: ShadowAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowAssignmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowAssignmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_shadow_assignment_coordinator(store: ShadowAssignmentStore, clock: Clock) -> ShadowAssignmentCoordinator:
    return ShadowAssignmentCoordinator(
        store=store,
        validator=default_shadow_assignment_validator(),
        clock=clock,
        journal=[],
    )


def shadow_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70617.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70617.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_shadow_assignment_code(code: str) -> str:
    """Puts a shadow assignment code in its canonical SA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SA-"):
        return clean
    return f"SA-{clean.replace(' ', '-')}"


def merge_shadow_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_shadow_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
