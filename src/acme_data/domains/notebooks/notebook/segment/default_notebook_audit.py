"""Default notebook audits: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class DefaultNotebookAuditStatus(StrEnum):
    """Where a default notebook audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultNotebookAudit:
    """A default notebook audit. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    weight: float
    quantity: int
    priority: int
    external_ref: str
    partition: str
    channel: str
    feature_name: str
    status: DefaultNotebookAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultNotebookAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultNotebookAuditStatus) -> bool:
        match self.status:
            case DefaultNotebookAuditStatus.PLANNED:
                match next_:
                    case DefaultNotebookAuditStatus.SCHEDULED | DefaultNotebookAuditStatus.CANCELLED:
                        return True
                return False
            case DefaultNotebookAuditStatus.SCHEDULED:
                return next_ == DefaultNotebookAuditStatus.COMPLETED or next_ == DefaultNotebookAuditStatus.CANCELLED
            case DefaultNotebookAuditStatus.IN_PROGRESS:
                match next_:
                    case DefaultNotebookAuditStatus.COMPLETED | DefaultNotebookAuditStatus.CANCELLED:
                        return True
                return False
            case DefaultNotebookAuditStatus.COMPLETED:
                match next_:
                    case DefaultNotebookAuditStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultNotebookAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default notebook audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.quantity) * self.amount, 2)

    def copy(self) -> DefaultNotebookAudit:
        return DefaultNotebookAudit(
            code=self.code,
            name=self.name,
            amount=self.amount,
            weight=self.weight,
            quantity=self.quantity,
            priority=self.priority,
            external_ref=self.external_ref,
            partition=self.partition,
            channel=self.channel,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_notebook_audit(code: str, name: str) -> DefaultNotebookAudit:
    """Starts a default notebook audit in status planned."""
    return DefaultNotebookAudit(
        code=code,
        name=name,
        amount=0.0,
        weight=0.0,
        quantity=0,
        priority=0,
        external_ref="",
        partition="",
        channel="",
        feature_name="",
        status=DefaultNotebookAuditStatus.PLANNED,
    )


class DefaultNotebookAuditRule(Protocol):
    """A rule a default notebook audit must pass. Check returns its problems, or none."""

    def check(self, item: DefaultNotebookAudit) -> list[str]: ...


@dataclass
class DefaultNotebookAuditRequiredNameRule:
    message: str

    def check(self, item: DefaultNotebookAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultNotebookAuditCodePrefixRule:
    prefix: str

    def check(self, item: DefaultNotebookAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultNotebookAuditPriorityRangeRule:
    min: int
    max: int

    def check(self, item: DefaultNotebookAudit) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class DefaultNotebookAuditValidator:
    """Runs every rule of a default notebook audit."""

    rules: list[DefaultNotebookAuditRule]

    def validate(self, item: DefaultNotebookAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultNotebookAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultNotebookAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_notebook_audit_validator() -> DefaultNotebookAuditValidator:
    return DefaultNotebookAuditValidator(
        rules=[DefaultNotebookAuditRequiredNameRule(message="default notebook audit needs a value"), DefaultNotebookAuditCodePrefixRule(prefix="X"), DefaultNotebookAuditPriorityRangeRule(min=16, max=120)],
    )


class DefaultNotebookAuditStore(Protocol):
    """Keeps default notebook audits by code."""

    def find(self, code: str) -> DefaultNotebookAudit | None: ...

    def save(self, item: DefaultNotebookAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultNotebookAudit]: ...


@dataclass
class MemoryDefaultNotebookAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultNotebookAudit]
    order: list[str]

    def find(self, code: str) -> DefaultNotebookAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultNotebookAudit) -> None:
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

    def list(self) -> list[DefaultNotebookAudit]:
        out: list[DefaultNotebookAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_notebook_audit_store() -> DefaultNotebookAuditStore:
    return MemoryDefaultNotebookAuditStore(items={}, order=[])


@dataclass
class CachedDefaultNotebookAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultNotebookAuditStore
    entries: dict[str, DefaultNotebookAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultNotebookAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultNotebookAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultNotebookAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultNotebookAudit]:
        return self.inner.list()


def new_cached_default_notebook_audit_store(
    inner: MemoryDefaultNotebookAuditStore,
    ttl: int,
    clock: Clock,
) -> DefaultNotebookAuditStore:
    return CachedDefaultNotebookAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultNotebookAuditQuery:
    """Selects default notebook audits. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultNotebookAudit) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultNotebookAudit]) -> list[DefaultNotebookAudit]:
        matched: list[DefaultNotebookAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_notebook_audits(
    store: DefaultNotebookAuditStore,
    query: DefaultNotebookAuditQuery,
) -> list[DefaultNotebookAudit]:
    return query.apply(store.list())


@dataclass
class DefaultNotebookAuditView:
    """How screens and exports show a default notebook audit."""

    code: str
    name_text: str
    amount: str
    weight: str
    quantity: str
    priority_text: str
    external_ref: str
    partition: str
    channel_text: str
    feature_name: str
    status_label: str


def to_default_notebook_audit_view(item: DefaultNotebookAudit) -> DefaultNotebookAuditView:
    return DefaultNotebookAuditView(
        code=item.code,
        name_text=item.name,
        amount=format(item.amount, ".2f"),
        weight=format(item.weight, ".2f"),
        quantity=str(item.quantity),
        priority_text=str(item.priority),
        external_ref=item.external_ref,
        partition=truncate(item.partition, 120),
        channel_text=item.channel,
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_default_notebook_audit_views(items: list[DefaultNotebookAudit]) -> list[DefaultNotebookAuditView]:
    views: list[DefaultNotebookAuditView] = []
    for item in items:
        views.append(to_default_notebook_audit_view(item))
    return views


def sum_default_notebook_audit_view(view: DefaultNotebookAuditView) -> float:
    parsed_amount = float(view.amount)
    parsed_weight = float(view.weight)
    parsed_quantity = int(view.quantity)
    return parsed_amount + parsed_weight + float(parsed_quantity)


@dataclass
class DefaultNotebookAuditDesk:
    """Moves default notebook audits through their life cycle and keeps a journal of what it did."""

    store: DefaultNotebookAuditStore
    validator: DefaultNotebookAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default notebook audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultNotebookAuditStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default notebook audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultNotebookAuditStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_default_notebook_audit_desk(store: DefaultNotebookAuditStore, clock: Clock) -> DefaultNotebookAuditDesk:
    return DefaultNotebookAuditDesk(
        store=store,
        validator=default_default_notebook_audit_validator(),
        clock=clock,
        journal=[],
    )


def default_notebook_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26691.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26691.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_notebook_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
