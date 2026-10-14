"""Lenient audit adjustments: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.purpose_notice.batched_purpose_notice import BatchedPurposeNotice
from acme_data.domains.governance.purpose.purpose_notice.default_purpose_preference import (
    default_purpose_preference_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class LenientAuditAdjustmentStatus(StrEnum):
    """Where a lenient audit adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientAuditAdjustment:
    """A lenient audit adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    model_id: str
    country: str
    floor_value: float
    summary: str
    timezone: str
    checksum: str
    phone: str
    status: LenientAuditAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAuditAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientAuditAdjustmentStatus) -> bool:
        match self.status:
            case LenientAuditAdjustmentStatus.IDLE:
                return next_ == LenientAuditAdjustmentStatus.WARMING or next_ == LenientAuditAdjustmentStatus.DRAINING
            case LenientAuditAdjustmentStatus.WARMING:
                return next_ == LenientAuditAdjustmentStatus.DRAINING or next_ == LenientAuditAdjustmentStatus.STOPPED
            case LenientAuditAdjustmentStatus.READY:
                match next_:
                    case LenientAuditAdjustmentStatus.DRAINING:
                        return True
                return False
            case LenientAuditAdjustmentStatus.DRAINING:
                return next_ == LenientAuditAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: LenientAuditAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient audit adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient audit adjustment'} {self.code}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> LenientAuditAdjustment:
        return LenientAuditAdjustment(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            country=self.country,
            floor_value=self.floor_value,
            summary=self.summary,
            timezone=self.timezone,
            checksum=self.checksum,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_audit_adjustment(code: str, title: str) -> LenientAuditAdjustment:
    """Starts a lenient audit adjustment in status idle."""
    return LenientAuditAdjustment(
        code=code,
        title=title,
        model_id="",
        country="",
        floor_value=0.0,
        summary="",
        timezone="",
        checksum="",
        phone="",
        status=LenientAuditAdjustmentStatus.IDLE,
    )


class LenientAuditAdjustmentRule(Protocol):
    """A rule a lenient audit adjustment must pass. Check returns its problems, or none."""

    def check(self, item: LenientAuditAdjustment) -> list[str]: ...


@dataclass
class LenientAuditAdjustmentRequiredModelIdRule:
    message: str

    def check(self, item: LenientAuditAdjustment) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAuditAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: LenientAuditAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAuditAdjustmentModelIdLengthRule:
    max_length: int

    def check(self, item: LenientAuditAdjustment) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAuditAdjustmentValidator:
    """Runs every rule of a lenient audit adjustment."""

    rules: list[LenientAuditAdjustmentRule]

    def validate(self, item: LenientAuditAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientAuditAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAuditAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_audit_adjustment_validator() -> LenientAuditAdjustmentValidator:
    return LenientAuditAdjustmentValidator(
        rules=[LenientAuditAdjustmentRequiredModelIdRule(message="lenient audit adjustment needs a value"), LenientAuditAdjustmentCodeLengthRule(max_length=3600), LenientAuditAdjustmentModelIdLengthRule(max_length=32)],
    )


class LenientAuditAdjustmentStore(Protocol):
    """Keeps lenient audit adjustments by code."""

    def find(self, code: str) -> LenientAuditAdjustment | None: ...

    def save(self, item: LenientAuditAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientAuditAdjustment]: ...


@dataclass
class MemoryLenientAuditAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientAuditAdjustment]
    order: list[str]

    def find(self, code: str) -> LenientAuditAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientAuditAdjustment) -> None:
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

    def list(self) -> list[LenientAuditAdjustment]:
        out: list[LenientAuditAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_audit_adjustment_store() -> LenientAuditAdjustmentStore:
    return MemoryLenientAuditAdjustmentStore(items={}, order=[])


@dataclass
class CachedLenientAuditAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientAuditAdjustmentStore
    entries: dict[str, LenientAuditAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientAuditAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientAuditAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientAuditAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientAuditAdjustment]:
        return self.inner.list()


def new_cached_lenient_audit_adjustment_store(
    inner: MemoryLenientAuditAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> LenientAuditAdjustmentStore:
    return CachedLenientAuditAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientAuditAdjustmentQuery:
    """Selects lenient audit adjustments. Empty fields match all."""

    country: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientAuditAdjustment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientAuditAdjustment]) -> list[LenientAuditAdjustment]:
        matched: list[LenientAuditAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_audit_adjustments(
    store: LenientAuditAdjustmentStore,
    query: LenientAuditAdjustmentQuery,
) -> list[LenientAuditAdjustment]:
    return query.apply(store.list())


@dataclass
class LenientAuditAdjustmentView:
    """How screens and exports show a lenient audit adjustment."""

    code: str
    title_text: str
    model_id: str
    country: str
    floor_value: str
    summary_text: str
    timezone: str
    checksum_text: str
    phone: str
    status_label: str


def to_lenient_audit_adjustment_view(item: LenientAuditAdjustment) -> LenientAuditAdjustmentView:
    return LenientAuditAdjustmentView(
        code=item.code,
        title_text=item.title,
        model_id=item.model_id,
        country=truncate(item.country, 120),
        floor_value=format(item.floor_value, ".2f"),
        summary_text=item.summary,
        timezone=truncate(item.timezone, 80),
        checksum_text=item.checksum,
        phone=truncate(item.phone, 40),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_audit_adjustment_views(items: list[LenientAuditAdjustment]) -> list[LenientAuditAdjustmentView]:
    views: list[LenientAuditAdjustmentView] = []
    for item in items:
        views.append(to_lenient_audit_adjustment_view(item))
    return views


def sum_lenient_audit_adjustment_view(view: LenientAuditAdjustmentView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


@dataclass
class LenientAuditAdjustmentManager:
    """Moves lenient audit adjustments through their life cycle and keeps a journal of what it did."""

    store: LenientAuditAdjustmentStore
    validator: LenientAuditAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient audit adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientAuditAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient audit adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientAuditAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_lenient_audit_adjustment_manager(
    store: LenientAuditAdjustmentStore,
    clock: Clock,
) -> LenientAuditAdjustmentManager:
    return LenientAuditAdjustmentManager(
        store=store,
        validator=default_lenient_audit_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def classify_lenient_audit_adjustment(score: float) -> str:
    """Names the band a lenient audit adjustment score falls in."""
    if score < 19.9:
        return "elevated"
    if score < 36.3:
        return "ok"
    if score < 74.0:
        return "low"
    if score < 82.1:
        return "minimal"
    return "critical"


def lenient_audit_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_batched_purpose_notices_for_adjustment(items: list[BatchedPurposeNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_lenient_audit_adjustments_from_notice(items: list[BatchedPurposeNotice]) -> list[LenientAuditAdjustment]:
    out: list[LenientAuditAdjustment] = []
    for item in items:
        derived = new_lenient_audit_adjustment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_lenient_audit_adjustment(item: LenientAuditAdjustment) -> float:
    return default_purpose_preference_weight(8, True)
