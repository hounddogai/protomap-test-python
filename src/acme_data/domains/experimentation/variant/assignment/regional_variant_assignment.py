"""Regional variant assignments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RegionalVariantAssignmentStatus(StrEnum):
    """Where a regional variant assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalVariantAssignment:
    """A regional variant assignment as the variant team keeps it."""

    code: str
    label: str
    active: bool
    weight: float
    contact_email: str
    status: RegionalVariantAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalVariantAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalVariantAssignmentStatus) -> bool:
        match self.status:
            case RegionalVariantAssignmentStatus.IDLE:
                match next_:
                    case RegionalVariantAssignmentStatus.READY:
                        return True
                return False
            case RegionalVariantAssignmentStatus.WARMING:
                return next_ == RegionalVariantAssignmentStatus.READY or next_ == RegionalVariantAssignmentStatus.DRAINING
            case RegionalVariantAssignmentStatus.READY:
                match next_:
                    case RegionalVariantAssignmentStatus.DRAINING | RegionalVariantAssignmentStatus.STOPPED:
                        return True
                return False
            case RegionalVariantAssignmentStatus.DRAINING:
                match next_:
                    case RegionalVariantAssignmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalVariantAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional variant assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional variant assignment'} {self.code}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> RegionalVariantAssignment:
        return RegionalVariantAssignment(
            code=self.code,
            label=self.label,
            active=self.active,
            weight=self.weight,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_variant_assignment(code: str, label: str) -> RegionalVariantAssignment:
    """Starts a regional variant assignment in status idle."""
    return RegionalVariantAssignment(
        code=code,
        label=label,
        active=False,
        weight=0.0,
        contact_email="",
        status=RegionalVariantAssignmentStatus.IDLE,
    )


class RegionalVariantAssignmentRule(Protocol):
    """A rule a regional variant assignment must pass. Check returns its problems, or none."""

    def check(self, item: RegionalVariantAssignment) -> list[str]: ...


@dataclass
class RegionalVariantAssignmentRequiredCodeRule:
    message: str

    def check(self, item: RegionalVariantAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalVariantAssignmentRequiredLabelRule:
    message: str

    def check(self, item: RegionalVariantAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalVariantAssignmentActiveGuardRule:
    limit: float

    def check(self, item: RegionalVariantAssignment) -> list[str]:
        if item.active and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while active"]
        return []


@dataclass
class RegionalVariantAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: RegionalVariantAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalVariantAssignmentValidator:
    """Runs every rule of a regional variant assignment."""

    rules: list[RegionalVariantAssignmentRule]

    def validate(self, item: RegionalVariantAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalVariantAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalVariantAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_variant_assignment_validator() -> RegionalVariantAssignmentValidator:
    return RegionalVariantAssignmentValidator(
        rules=[RegionalVariantAssignmentRequiredCodeRule(message="regional variant assignment needs an entry"), RegionalVariantAssignmentRequiredLabelRule(message="regional variant assignment needs this field"), RegionalVariantAssignmentActiveGuardRule(limit=6.6), RegionalVariantAssignmentCodePrefixRule(prefix="Q")],
    )


class RegionalVariantAssignmentStore(Protocol):
    """Keeps regional variant assignments by code."""

    def find(self, code: str) -> RegionalVariantAssignment | None: ...

    def save(self, item: RegionalVariantAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalVariantAssignment]: ...


@dataclass
class MemoryRegionalVariantAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalVariantAssignment]
    order: list[str]

    def find(self, code: str) -> RegionalVariantAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalVariantAssignment) -> None:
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

    def list(self) -> list[RegionalVariantAssignment]:
        out: list[RegionalVariantAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_variant_assignment_store() -> RegionalVariantAssignmentStore:
    return MemoryRegionalVariantAssignmentStore(items={}, order=[])


@dataclass
class CachedRegionalVariantAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalVariantAssignmentStore
    entries: dict[str, RegionalVariantAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalVariantAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalVariantAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalVariantAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalVariantAssignment]:
        return self.inner.list()


def new_cached_regional_variant_assignment_store(
    inner: MemoryRegionalVariantAssignmentStore,
    ttl: int,
    clock: Clock,
) -> RegionalVariantAssignmentStore:
    return CachedRegionalVariantAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalVariantAssignmentQuery:
    """Selects regional variant assignments. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalVariantAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalVariantAssignment]) -> list[RegionalVariantAssignment]:
        matched: list[RegionalVariantAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_variant_assignments(
    store: RegionalVariantAssignmentStore,
    query: RegionalVariantAssignmentQuery,
) -> list[RegionalVariantAssignment]:
    return query.apply(store.list())


@dataclass
class RegionalVariantAssignmentView:
    """How screens and exports show a regional variant assignment."""

    code: str
    label: str
    active: str
    weight: str
    contact_email_text: str
    status_label: str


def to_regional_variant_assignment_view(item: RegionalVariantAssignment) -> RegionalVariantAssignmentView:
    return RegionalVariantAssignmentView(
        code=truncate(item.code, 40),
        label=truncate(item.label, 120),
        active=f"{item.active}",
        weight=format(item.weight, ".2f"),
        contact_email_text=truncate(item.contact_email, 80),
        status_label=f"{item.status}".upper(),
    )


def to_regional_variant_assignment_views(
    items: list[RegionalVariantAssignment],
) -> list[RegionalVariantAssignmentView]:
    views: list[RegionalVariantAssignmentView] = []
    for item in items:
        views.append(to_regional_variant_assignment_view(item))
    return views


def sum_regional_variant_assignment_view(view: RegionalVariantAssignmentView) -> float:
    parsed_weight = float(view.weight)
    return parsed_weight


@dataclass
class RegionalVariantAssignmentDesk:
    """Moves regional variant assignments through their life cycle and keeps a journal of what it did."""

    store: RegionalVariantAssignmentStore
    validator: RegionalVariantAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional variant assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalVariantAssignmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional variant assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalVariantAssignmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_regional_variant_assignment_desk(
    store: RegionalVariantAssignmentStore,
    clock: Clock,
) -> RegionalVariantAssignmentDesk:
    return RegionalVariantAssignmentDesk(
        store=store,
        validator=default_regional_variant_assignment_validator(),
        clock=clock,
        journal=[],
    )


def regional_variant_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73981.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73981.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_regional_variant_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_variant_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
