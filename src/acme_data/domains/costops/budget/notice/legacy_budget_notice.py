"""Legacy budget notices: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyBudgetNoticeStatus(StrEnum):
    """Where a legacy budget notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyBudgetNotice:
    """A legacy budget notice as the budget team keeps it."""

    code: str
    name: str
    phone: str
    freshness_hours: int
    archived: bool
    quantity: int
    floor_value: float
    timezone: str
    status: LegacyBudgetNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyBudgetNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyBudgetNoticeStatus) -> bool:
        match self.status:
            case LegacyBudgetNoticeStatus.PLANNED:
                match next_:
                    case LegacyBudgetNoticeStatus.IN_PROGRESS | LegacyBudgetNoticeStatus.CANCELLED:
                        return True
                return False
            case LegacyBudgetNoticeStatus.SCHEDULED:
                match next_:
                    case LegacyBudgetNoticeStatus.CANCELLED:
                        return True
                return False
            case LegacyBudgetNoticeStatus.IN_PROGRESS:
                match next_:
                    case LegacyBudgetNoticeStatus.CANCELLED:
                        return True
                return False
            case LegacyBudgetNoticeStatus.COMPLETED:
                match next_:
                    case LegacyBudgetNoticeStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyBudgetNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy budget notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(self.floor_value + float(self.freshness_hours), 2)

    def copy(self) -> LegacyBudgetNotice:
        return LegacyBudgetNotice(
            code=self.code,
            name=self.name,
            phone=self.phone,
            freshness_hours=self.freshness_hours,
            archived=self.archived,
            quantity=self.quantity,
            floor_value=self.floor_value,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_budget_notice(code: str, name: str) -> LegacyBudgetNotice:
    """Starts a legacy budget notice in status planned."""
    return LegacyBudgetNotice(
        code=code,
        name=name,
        phone="",
        freshness_hours=0,
        archived=False,
        quantity=0,
        floor_value=0.0,
        timezone="",
        status=LegacyBudgetNoticeStatus.PLANNED,
    )


class LegacyBudgetNoticeRule(Protocol):
    """A rule a legacy budget notice must pass. Check returns its problems, or none."""

    def check(self, item: LegacyBudgetNotice) -> list[str]: ...


@dataclass
class LegacyBudgetNoticeFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: LegacyBudgetNotice) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyBudgetNoticeRequiredTimezoneRule:
    message: str

    def check(self, item: LegacyBudgetNotice) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyBudgetNoticeAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: LegacyBudgetNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is missing"]
        return []


@dataclass
class LegacyBudgetNoticeQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyBudgetNotice) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyBudgetNoticeValidator:
    """Runs every rule of a legacy budget notice."""

    rules: list[LegacyBudgetNoticeRule]

    def validate(self, item: LegacyBudgetNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyBudgetNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyBudgetNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_budget_notice_validator() -> LegacyBudgetNoticeValidator:
    return LegacyBudgetNoticeValidator(
        rules=[LegacyBudgetNoticeFreshnessHoursRangeRule(min=80, max=120), LegacyBudgetNoticeRequiredTimezoneRule(message="legacy budget notice needs a value"), LegacyBudgetNoticeAllowedTimezoneRule(allowed=["capped", "fallback"]), LegacyBudgetNoticeQuantityRangeRule(min=1000, max=3600)],
    )


class LegacyBudgetNoticeStore(Protocol):
    """Keeps legacy budget notices by code."""

    def find(self, code: str) -> LegacyBudgetNotice | None: ...

    def save(self, item: LegacyBudgetNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyBudgetNotice]: ...


@dataclass
class MemoryLegacyBudgetNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyBudgetNotice]
    order: list[str]

    def find(self, code: str) -> LegacyBudgetNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyBudgetNotice) -> None:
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

    def list(self) -> list[LegacyBudgetNotice]:
        out: list[LegacyBudgetNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_budget_notice_store() -> LegacyBudgetNoticeStore:
    return MemoryLegacyBudgetNoticeStore(items={}, order=[])


@dataclass
class CachedLegacyBudgetNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyBudgetNoticeStore
    entries: dict[str, LegacyBudgetNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyBudgetNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyBudgetNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyBudgetNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyBudgetNotice]:
        return self.inner.list()


def new_cached_legacy_budget_notice_store(
    inner: MemoryLegacyBudgetNoticeStore,
    ttl: int,
    clock: Clock,
) -> LegacyBudgetNoticeStore:
    return CachedLegacyBudgetNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyBudgetNoticeQuery:
    """Selects legacy budget notices. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyBudgetNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyBudgetNotice]) -> list[LegacyBudgetNotice]:
        matched: list[LegacyBudgetNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_budget_notices(
    store: LegacyBudgetNoticeStore,
    query: LegacyBudgetNoticeQuery,
) -> list[LegacyBudgetNotice]:
    return query.apply(store.list())


@dataclass
class LegacyBudgetNoticeReport:
    """Totals of legacy budget notices by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_legacy_budget_notice_report(
    title: str,
    items: list[LegacyBudgetNotice],
    clock: Clock,
) -> LegacyBudgetNoticeReport:
    groups: dict[str, list[LegacyBudgetNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyBudgetNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return LegacyBudgetNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyBudgetNoticeWorkflow:
    """Moves legacy budget notices through their life cycle and keeps a journal of what it did."""

    store: LegacyBudgetNoticeStore
    validator: LegacyBudgetNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy budget notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyBudgetNoticeStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy budget notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyBudgetNoticeStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_legacy_budget_notice_workflow(store: LegacyBudgetNoticeStore, clock: Clock) -> LegacyBudgetNoticeWorkflow:
    return LegacyBudgetNoticeWorkflow(
        store=store,
        validator=default_legacy_budget_notice_validator(),
        clock=clock,
        journal=[],
    )


def legacy_budget_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_budget_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def legacy_budget_notice_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def legacy_budget_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8249.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8249.0:
            break
        spent += amount
        accepted += 1
    return accepted
