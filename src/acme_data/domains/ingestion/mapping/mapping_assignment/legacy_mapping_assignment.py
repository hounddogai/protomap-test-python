"""Legacy mapping assignments: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.record_item.scheduled_sync_run_record import (
    ScheduledSyncRunRecord,
    scheduled_sync_run_record_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class LegacyMappingAssignmentStatus(StrEnum):
    """Where a legacy mapping assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyMappingAssignment:
    """The record of a legacy mapping assignment and its current status."""

    code: str
    title: str
    bytes_scanned: int
    contact_email: str
    maximum: float
    attributes: dict[str, str]
    updated_at: int
    status: LegacyMappingAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMappingAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyMappingAssignmentStatus) -> bool:
        match self.status:
            case LegacyMappingAssignmentStatus.OPEN:
                return next_ == LegacyMappingAssignmentStatus.IN_REVIEW or next_ == LegacyMappingAssignmentStatus.RESOLVED
            case LegacyMappingAssignmentStatus.IN_REVIEW:
                match next_:
                    case LegacyMappingAssignmentStatus.REOPENED | LegacyMappingAssignmentStatus.ARCHIVED:
                        return True
                return False
            case LegacyMappingAssignmentStatus.RESOLVED:
                return next_ == LegacyMappingAssignmentStatus.ARCHIVED
            case LegacyMappingAssignmentStatus.REOPENED:
                match next_:
                    case LegacyMappingAssignmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMappingAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy mapping assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.updated_at) - self.maximum, 2)

    def copy(self) -> LegacyMappingAssignment:
        return LegacyMappingAssignment(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            contact_email=self.contact_email,
            maximum=self.maximum,
            attributes=self.attributes,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_mapping_assignment(code: str, title: str) -> LegacyMappingAssignment:
    """Starts a legacy mapping assignment in status open."""
    return LegacyMappingAssignment(
        code=code,
        title=title,
        bytes_scanned=0,
        contact_email="",
        maximum=0.0,
        attributes={},
        updated_at=0,
        status=LegacyMappingAssignmentStatus.OPEN,
    )


class LegacyMappingAssignmentRule(Protocol):
    """A rule a legacy mapping assignment must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMappingAssignment) -> list[str]: ...


@dataclass
class LegacyMappingAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: LegacyMappingAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyMappingAssignmentRequiredCodeRule:
    message: str

    def check(self, item: LegacyMappingAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMappingAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: LegacyMappingAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMappingAssignmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyMappingAssignment) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyMappingAssignmentRequiredContactEmailRule:
    message: str

    def check(self, item: LegacyMappingAssignment) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMappingAssignmentValidator:
    """Runs every rule of a legacy mapping assignment."""

    rules: list[LegacyMappingAssignmentRule]

    def validate(self, item: LegacyMappingAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyMappingAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMappingAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_mapping_assignment_validator() -> LegacyMappingAssignmentValidator:
    return LegacyMappingAssignmentValidator(
        rules=[LegacyMappingAssignmentCodePrefixRule(prefix="Q"), LegacyMappingAssignmentRequiredCodeRule(message="legacy mapping assignment needs this field"), LegacyMappingAssignmentTitleLengthRule(max_length=255), LegacyMappingAssignmentMaximumRangeRule(min=0.1, max=3007.2), LegacyMappingAssignmentRequiredContactEmailRule(message="legacy mapping assignment needs this field")],
    )


class LegacyMappingAssignmentStore(Protocol):
    """Keeps legacy mapping assignments by code."""

    def find(self, code: str) -> LegacyMappingAssignment | None: ...

    def save(self, item: LegacyMappingAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMappingAssignment]: ...


@dataclass
class MemoryLegacyMappingAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMappingAssignment]
    order: list[str]

    def find(self, code: str) -> LegacyMappingAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMappingAssignment) -> None:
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

    def list(self) -> list[LegacyMappingAssignment]:
        out: list[LegacyMappingAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_mapping_assignment_store() -> LegacyMappingAssignmentStore:
    return MemoryLegacyMappingAssignmentStore(items={}, order=[])


@dataclass
class CachedLegacyMappingAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMappingAssignmentStore
    entries: dict[str, LegacyMappingAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMappingAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMappingAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMappingAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMappingAssignment]:
        return self.inner.list()


def new_cached_legacy_mapping_assignment_store(
    inner: MemoryLegacyMappingAssignmentStore,
    ttl: int,
    clock: Clock,
) -> LegacyMappingAssignmentStore:
    return CachedLegacyMappingAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMappingAssignmentQuery:
    """Selects legacy mapping assignments. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMappingAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMappingAssignment]) -> list[LegacyMappingAssignment]:
        matched: list[LegacyMappingAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_mapping_assignments(
    store: LegacyMappingAssignmentStore,
    query: LegacyMappingAssignmentQuery,
) -> list[LegacyMappingAssignment]:
    return query.apply(store.list())


class LegacyMappingAssignmentFactor(Protocol):
    """One step of the legacy mapping assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyMappingAssignment, value: float) -> float: ...


@dataclass
class MinimumLegacyMappingAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyMappingAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyMappingAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyMappingAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyMappingAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyMappingAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyMappingAssignmentUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: LegacyMappingAssignment, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class RoundingLegacyMappingAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyMappingAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyMappingAssignmentEngine:
    """Runs the legacy mapping assignment steps in order and keeps a trace of each."""

    steps: list[LegacyMappingAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyMappingAssignment) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyMappingAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_mapping_assignment_engine(flags: Registry) -> LegacyMappingAssignmentEngine:
    return LegacyMappingAssignmentEngine(
        steps=[MinimumLegacyMappingAssignmentAdjuster(minimum=14.4), FlaggedLegacyMappingAssignmentAdjuster(flags=flags, flag="legacy-mapping-assignment-fallback", percent=-2.4), CapLegacyMappingAssignmentAdjuster(cap=15334.0), LegacyMappingAssignmentUpdatedAtOffsetAdjuster(weight=0.79), RoundingLegacyMappingAssignmentAdjuster(step=5.0)],
        trace=[],
        floor=0.4,
        ceiling=48935.3,
    )


@dataclass
class LegacyMappingAssignmentView:
    """How screens and exports show a legacy mapping assignment."""

    code_text: str
    title: str
    bytes_scanned: str
    contact_email: str
    maximum_text: str
    updated_at: str
    status_label: str


def to_legacy_mapping_assignment_view(item: LegacyMappingAssignment) -> LegacyMappingAssignmentView:
    return LegacyMappingAssignmentView(
        code_text=item.code,
        title=item.title,
        bytes_scanned=str(item.bytes_scanned),
        contact_email=item.contact_email,
        maximum_text=format(item.maximum, ".2f"),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_mapping_assignment_views(items: list[LegacyMappingAssignment]) -> list[LegacyMappingAssignmentView]:
    views: list[LegacyMappingAssignmentView] = []
    for item in items:
        views.append(to_legacy_mapping_assignment_view(item))
    return views


def sum_legacy_mapping_assignment_view(view: LegacyMappingAssignmentView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_maximum = float(view.maximum_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_bytes_scanned) + parsed_maximum + float(parsed_updated_at)


@dataclass
class LegacyMappingAssignmentCoordinator:
    """Moves legacy mapping assignments through their life cycle and keeps a journal of what it did."""

    store: LegacyMappingAssignmentStore
    validator: LegacyMappingAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: LegacyMappingAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy mapping assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMappingAssignmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy mapping assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMappingAssignmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy mapping assignment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_mapping_assignment_coordinator(
    store: LegacyMappingAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> LegacyMappingAssignmentCoordinator:
    return LegacyMappingAssignmentCoordinator(
        store=store,
        validator=default_legacy_mapping_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_mapping_assignment_engine(flags),
    )


def legacy_mapping_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77327.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77327.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_mapping_assignment(score: float) -> str:
    """Names the band a legacy mapping assignment score falls in."""
    if score < 7.5:
        return "watch"
    if score < 8.3:
        return "minimal"
    if score < 46.6:
        return "ok"
    return "low"


def normalize_legacy_mapping_assignment_code(code: str) -> str:
    """Puts a legacy mapping assignment code in its canonical LMA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMA-"):
        return clean
    return f"LMA-{clean.replace(' ', '-')}"


def legacy_mapping_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_sync_run_records_for_assignment(items: list[ScheduledSyncRunRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_legacy_mapping_assignments_from_record(
    items: list[ScheduledSyncRunRecord],
) -> list[LegacyMappingAssignment]:
    out: list[LegacyMappingAssignment] = []
    for item in items:
        derived = new_legacy_mapping_assignment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_legacy_mapping_assignment(item: LegacyMappingAssignment) -> str:
    return scheduled_sync_run_record_bucket(item.adjusted_total())
