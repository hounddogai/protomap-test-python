"""Dead letter audits: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class DeadLetterAuditStatus(StrEnum):
    """Where a dead letter audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterAudit:
    """A dead letter audit. Its code is unique within a tenant."""

    code: str
    label: str
    amount: float
    active: bool
    row_count: int
    freshness_hours: int
    visible: bool
    status: DeadLetterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterAuditStatus) -> bool:
        match self.status:
            case DeadLetterAuditStatus.PLANNED:
                return next_ == DeadLetterAuditStatus.COMPLETED
            case DeadLetterAuditStatus.SCHEDULED:
                return next_ == DeadLetterAuditStatus.IN_PROGRESS or next_ == DeadLetterAuditStatus.COMPLETED
            case DeadLetterAuditStatus.IN_PROGRESS:
                match next_:
                    case DeadLetterAuditStatus.COMPLETED:
                        return True
                return False
            case DeadLetterAuditStatus.COMPLETED:
                return next_ == DeadLetterAuditStatus.CANCELLED
        return False

    def move_to(self, next_: DeadLetterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_total(self) -> float:
        return round(self.amount - float(self.freshness_hours), 2)

    def copy(self) -> DeadLetterAudit:
        return DeadLetterAudit(
            code=self.code,
            label=self.label,
            amount=self.amount,
            active=self.active,
            row_count=self.row_count,
            freshness_hours=self.freshness_hours,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dead_letter_audit(code: str, label: str) -> DeadLetterAudit:
    """Starts a dead letter audit in status planned."""
    return DeadLetterAudit(
        code=code,
        label=label,
        amount=0.0,
        active=False,
        row_count=0,
        freshness_hours=0,
        visible=False,
        status=DeadLetterAuditStatus.PLANNED,
    )


class DeadLetterAuditRule(Protocol):
    """A rule a dead letter audit must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterAudit) -> list[str]: ...


@dataclass
class DeadLetterAuditLabelLengthRule:
    max_length: int

    def check(self, item: DeadLetterAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterAuditRowCountRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterAudit) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterAuditFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterAudit) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterAuditCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterAuditCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterAuditAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DeadLetterAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class DeadLetterAuditValidator:
    """Runs every rule of a dead letter audit."""

    rules: list[DeadLetterAuditRule]

    def validate(self, item: DeadLetterAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_audit_validator() -> DeadLetterAuditValidator:
    return DeadLetterAuditValidator(
        rules=[DeadLetterAuditLabelLengthRule(max_length=32), DeadLetterAuditRowCountRangeRule(min=1000, max=86400), DeadLetterAuditFreshnessHoursRangeRule(min=32, max=80), DeadLetterAuditCodeLengthRule(max_length=120), DeadLetterAuditCodePrefixRule(prefix="REF"), DeadLetterAuditAllowedLabelRule(allowed=["capped"])],
    )


class DeadLetterAuditStore(Protocol):
    """Keeps dead letter audits by code."""

    def find(self, code: str) -> DeadLetterAudit | None: ...

    def save(self, item: DeadLetterAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterAudit]: ...


@dataclass
class MemoryDeadLetterAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterAudit]
    order: list[str]

    def find(self, code: str) -> DeadLetterAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterAudit) -> None:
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

    def list(self) -> list[DeadLetterAudit]:
        out: list[DeadLetterAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_audit_store() -> DeadLetterAuditStore:
    return MemoryDeadLetterAuditStore(items={}, order=[])


@dataclass
class CachedDeadLetterAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterAuditStore
    entries: dict[str, DeadLetterAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterAudit]:
        return self.inner.list()


def new_cached_dead_letter_audit_store(
    inner: MemoryDeadLetterAuditStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterAuditStore:
    return CachedDeadLetterAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterAuditQuery:
    """Selects dead letter audits. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterAudit]) -> list[DeadLetterAudit]:
        matched: list[DeadLetterAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_audits(store: DeadLetterAuditStore, query: DeadLetterAuditQuery) -> list[DeadLetterAudit]:
    return query.apply(store.list())


@dataclass
class DeadLetterAuditView:
    """How screens and exports show a dead letter audit."""

    code: str
    label: str
    amount_text: str
    active: str
    row_count: str
    freshness_hours: str
    visible: str
    status_label: str


def to_dead_letter_audit_view(item: DeadLetterAudit) -> DeadLetterAuditView:
    return DeadLetterAuditView(
        code=item.code,
        label=truncate(item.label, 40),
        amount_text=format(item.amount, ".2f"),
        active=f"{item.active}",
        row_count=str(item.row_count),
        freshness_hours=str(item.freshness_hours),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_audit_views(items: list[DeadLetterAudit]) -> list[DeadLetterAuditView]:
    views: list[DeadLetterAuditView] = []
    for item in items:
        views.append(to_dead_letter_audit_view(item))
    return views


def sum_dead_letter_audit_view(view: DeadLetterAuditView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_row_count = int(view.row_count)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_amount + float(parsed_row_count) + float(parsed_freshness_hours)


def dead_letter_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dead_letter_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
