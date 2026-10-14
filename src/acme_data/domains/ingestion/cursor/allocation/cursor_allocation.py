"""Cursor allocations: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorAllocationStatus(StrEnum):
    """Where a cursor allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorAllocation:
    """One cursor allocation, with what the planners need to act on it."""

    code: str
    name: str
    owner_id: str
    owner_team: str
    amount: float
    status: CursorAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorAllocationStatus) -> bool:
        match self.status:
            case CursorAllocationStatus.CREATED:
                match next_:
                    case CursorAllocationStatus.VALIDATED | CursorAllocationStatus.RETIRED:
                        return True
                return False
            case CursorAllocationStatus.VALIDATED:
                match next_:
                    case CursorAllocationStatus.PUBLISHED | CursorAllocationStatus.RETIRED:
                        return True
                return False
            case CursorAllocationStatus.PUBLISHED:
                return next_ == CursorAllocationStatus.RETIRED
        return False

    def move_to(self, next_: CursorAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> CursorAllocation:
        return CursorAllocation(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            owner_team=self.owner_team,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_cursor_allocation(code: str, name: str) -> CursorAllocation:
    """Starts a cursor allocation in status created."""
    return CursorAllocation(
        code=code,
        name=name,
        owner_id="",
        owner_team="",
        amount=0.0,
        status=CursorAllocationStatus.CREATED,
    )


class CursorAllocationRule(Protocol):
    """A rule a cursor allocation must pass. Check returns its problems, or none."""

    def check(self, item: CursorAllocation) -> list[str]: ...


@dataclass
class CursorAllocationAmountRangeRule:
    min: float
    max: float

    def check(self, item: CursorAllocation) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorAllocationRequiredCodeRule:
    message: str

    def check(self, item: CursorAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorAllocationCodeLengthRule:
    max_length: int

    def check(self, item: CursorAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorAllocationOwnerIdLengthRule:
    max_length: int

    def check(self, item: CursorAllocation) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorAllocationValidator:
    """Runs every rule of a cursor allocation."""

    rules: list[CursorAllocationRule]

    def validate(self, item: CursorAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_allocation_validator() -> CursorAllocationValidator:
    return CursorAllocationValidator(
        rules=[CursorAllocationAmountRangeRule(min=4.4, max=1040.2), CursorAllocationRequiredCodeRule(message="cursor allocation needs this field"), CursorAllocationCodeLengthRule(max_length=3600), CursorAllocationOwnerIdLengthRule(max_length=3600)],
    )


class CursorAllocationStore(Protocol):
    """Keeps cursor allocations by code."""

    def find(self, code: str) -> CursorAllocation | None: ...

    def save(self, item: CursorAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorAllocation]: ...


@dataclass
class MemoryCursorAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorAllocation]
    order: list[str]

    def find(self, code: str) -> CursorAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorAllocation) -> None:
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

    def list(self) -> list[CursorAllocation]:
        out: list[CursorAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_allocation_store() -> CursorAllocationStore:
    return MemoryCursorAllocationStore(items={}, order=[])


@dataclass
class CachedCursorAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorAllocationStore
    entries: dict[str, CursorAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorAllocation]:
        return self.inner.list()


def new_cached_cursor_allocation_store(
    inner: MemoryCursorAllocationStore,
    ttl: int,
    clock: Clock,
) -> CursorAllocationStore:
    return CachedCursorAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorAllocationQuery:
    """Selects cursor allocations. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorAllocation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorAllocation]) -> list[CursorAllocation]:
        matched: list[CursorAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_allocations(store: CursorAllocationStore, query: CursorAllocationQuery) -> list[CursorAllocation]:
    return query.apply(store.list())


@dataclass
class CursorAllocationView:
    """How screens and exports show a cursor allocation."""

    code_text: str
    name: str
    owner_id: str
    owner_team: str
    amount_text: str
    status_label: str


def to_cursor_allocation_view(item: CursorAllocation) -> CursorAllocationView:
    return CursorAllocationView(
        code_text=item.code,
        name=item.name,
        owner_id=item.owner_id,
        owner_team=item.owner_team,
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_allocation_views(items: list[CursorAllocation]) -> list[CursorAllocationView]:
    views: list[CursorAllocationView] = []
    for item in items:
        views.append(to_cursor_allocation_view(item))
    return views


def sum_cursor_allocation_view(view: CursorAllocationView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


@dataclass
class CursorAllocationReport:
    """Totals of cursor allocations by owner team."""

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


def build_cursor_allocation_report(
    title: str,
    items: list[CursorAllocation],
    clock: Clock,
) -> CursorAllocationReport:
    groups: dict[str, list[CursorAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CursorAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cursor_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50884.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50884.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cursor_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_cursor_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_cursor_allocation_code(code: str) -> str:
    """Puts a cursor allocation code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"
