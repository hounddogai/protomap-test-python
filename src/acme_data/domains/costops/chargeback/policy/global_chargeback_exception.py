"""Global chargeback exceptions: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalChargebackExceptionStatus(StrEnum):
    """Where a global chargeback exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalChargebackException:
    """A global chargeback exception. Its code is unique within a tenant."""

    code: str
    name: str
    owner_team: str
    label: str
    window_days: int
    ends_at: int
    checksum: str
    quantity: int
    expires_at: int
    amount: float
    cost: float
    status: GlobalChargebackExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalChargebackExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalChargebackExceptionStatus) -> bool:
        match self.status:
            case GlobalChargebackExceptionStatus.NEW:
                match next_:
                    case GlobalChargebackExceptionStatus.QUEUED:
                        return True
                return False
            case GlobalChargebackExceptionStatus.QUEUED:
                match next_:
                    case GlobalChargebackExceptionStatus.RUNNING | GlobalChargebackExceptionStatus.FAILED:
                        return True
                return False
            case GlobalChargebackExceptionStatus.RUNNING:
                match next_:
                    case GlobalChargebackExceptionStatus.DONE | GlobalChargebackExceptionStatus.FAILED:
                        return True
                return False
            case GlobalChargebackExceptionStatus.DONE:
                return next_ == GlobalChargebackExceptionStatus.FAILED
        return False

    def move_to(self, next_: GlobalChargebackExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global chargeback exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'global chargeback exception'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.expires_at) * self.cost, 2)

    def copy(self) -> GlobalChargebackException:
        return GlobalChargebackException(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            label=self.label,
            window_days=self.window_days,
            ends_at=self.ends_at,
            checksum=self.checksum,
            quantity=self.quantity,
            expires_at=self.expires_at,
            amount=self.amount,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_chargeback_exception(code: str, name: str) -> GlobalChargebackException:
    """Starts a global chargeback exception in status new."""
    return GlobalChargebackException(
        code=code,
        name=name,
        owner_team="",
        label="",
        window_days=0,
        ends_at=0,
        checksum="",
        quantity=0,
        expires_at=0,
        amount=0.0,
        cost=0.0,
        status=GlobalChargebackExceptionStatus.NEW,
    )


class GlobalChargebackExceptionRule(Protocol):
    """A rule a global chargeback exception must pass. Check returns its problems, or none."""

    def check(self, item: GlobalChargebackException) -> list[str]: ...


@dataclass
class GlobalChargebackExceptionAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalChargebackException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class GlobalChargebackExceptionExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalChargebackException) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalChargebackExceptionCodeLengthRule:
    max_length: int

    def check(self, item: GlobalChargebackException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalChargebackExceptionNameLengthRule:
    max_length: int

    def check(self, item: GlobalChargebackException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalChargebackExceptionQuantityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalChargebackException) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class GlobalChargebackExceptionRequiredCodeRule:
    message: str

    def check(self, item: GlobalChargebackException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalChargebackExceptionValidator:
    """Runs every rule of a global chargeback exception."""

    rules: list[GlobalChargebackExceptionRule]

    def validate(self, item: GlobalChargebackException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalChargebackException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalChargebackException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_chargeback_exception_validator() -> GlobalChargebackExceptionValidator:
    return GlobalChargebackExceptionValidator(
        rules=[GlobalChargebackExceptionAllowedLabelRule(allowed=["global"]), GlobalChargebackExceptionExpiresAtRangeRule(min=120, max=1000), GlobalChargebackExceptionCodeLengthRule(max_length=3600), GlobalChargebackExceptionNameLengthRule(max_length=16), GlobalChargebackExceptionQuantityRangeRule(min=32, max=1000), GlobalChargebackExceptionRequiredCodeRule(message="global chargeback exception needs this field")],
    )


class GlobalChargebackExceptionStore(Protocol):
    """Keeps global chargeback exceptions by code."""

    def find(self, code: str) -> GlobalChargebackException | None: ...

    def save(self, item: GlobalChargebackException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalChargebackException]: ...


@dataclass
class MemoryGlobalChargebackExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalChargebackException]
    order: list[str]

    def find(self, code: str) -> GlobalChargebackException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalChargebackException) -> None:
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

    def list(self) -> list[GlobalChargebackException]:
        out: list[GlobalChargebackException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_chargeback_exception_store() -> GlobalChargebackExceptionStore:
    return MemoryGlobalChargebackExceptionStore(items={}, order=[])


@dataclass
class CachedGlobalChargebackExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalChargebackExceptionStore
    entries: dict[str, GlobalChargebackException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalChargebackException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalChargebackException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalChargebackException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalChargebackException]:
        return self.inner.list()


def new_cached_global_chargeback_exception_store(
    inner: MemoryGlobalChargebackExceptionStore,
    ttl: int,
    clock: Clock,
) -> GlobalChargebackExceptionStore:
    return CachedGlobalChargebackExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalChargebackExceptionQuery:
    """Selects global chargeback exceptions. Empty fields match all."""

    owner_team: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalChargebackException) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalChargebackException]) -> list[GlobalChargebackException]:
        matched: list[GlobalChargebackException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_chargeback_exceptions(
    store: GlobalChargebackExceptionStore,
    query: GlobalChargebackExceptionQuery,
) -> list[GlobalChargebackException]:
    return query.apply(store.list())


@dataclass
class GlobalChargebackExceptionView:
    """How screens and exports show a global chargeback exception."""

    code: str
    name: str
    owner_team_text: str
    label: str
    window_days: str
    ends_at: str
    checksum_text: str
    quantity: str
    expires_at_text: str
    amount_text: str
    cost: str
    status_label: str


def to_global_chargeback_exception_view(item: GlobalChargebackException) -> GlobalChargebackExceptionView:
    return GlobalChargebackExceptionView(
        code=item.code,
        name=item.name,
        owner_team_text=truncate(item.owner_team, 80),
        label=item.label,
        window_days=str(item.window_days),
        ends_at=str(item.ends_at),
        checksum_text=item.checksum,
        quantity=str(item.quantity),
        expires_at_text=str(item.expires_at),
        amount_text=format(item.amount, ".2f"),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_chargeback_exception_views(
    items: list[GlobalChargebackException],
) -> list[GlobalChargebackExceptionView]:
    views: list[GlobalChargebackExceptionView] = []
    for item in items:
        views.append(to_global_chargeback_exception_view(item))
    return views


def sum_global_chargeback_exception_view(view: GlobalChargebackExceptionView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_ends_at = int(view.ends_at)
    parsed_quantity = int(view.quantity)
    return float(parsed_window_days) + float(parsed_ends_at) + float(parsed_quantity)


@dataclass
class GlobalChargebackExceptionReport:
    """Totals of global chargeback exceptions by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_global_chargeback_exception_report(
    title: str,
    items: list[GlobalChargebackException],
    clock: Clock,
) -> GlobalChargebackExceptionReport:
    groups: dict[str, list[GlobalChargebackException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalChargebackException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return GlobalChargebackExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalChargebackExceptionCoordinator:
    """Moves global chargeback exceptions through their life cycle and keeps a journal of what it did."""

    store: GlobalChargebackExceptionStore
    validator: GlobalChargebackExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global chargeback exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalChargebackExceptionStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global chargeback exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalChargebackExceptionStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_global_chargeback_exception_coordinator(
    store: GlobalChargebackExceptionStore,
    clock: Clock,
) -> GlobalChargebackExceptionCoordinator:
    return GlobalChargebackExceptionCoordinator(
        store=store,
        validator=default_global_chargeback_exception_validator(),
        clock=clock,
        journal=[],
    )


def classify_global_chargeback_exception(score: float) -> str:
    """Names the band a global chargeback exception score falls in."""
    if score < 10.5:
        return "critical"
    if score < 47.8:
        return "ok"
    if score < 54.1:
        return "minimal"
    if score < 69.2:
        return "low"
    return "high"


def global_chargeback_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_global_chargeback_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_chargeback_exception_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
