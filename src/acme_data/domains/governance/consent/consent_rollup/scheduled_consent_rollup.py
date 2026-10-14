"""Scheduled consent rollups: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledConsentRollupStatus(StrEnum):
    """Where a scheduled consent rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledConsentRollup:
    """A scheduled consent rollup. Its code is unique within a tenant."""

    code: str
    name: str
    checksum: str
    ends_at: int
    budget: float
    discount: float
    country: str
    phone: str
    starts_at: int
    visible: bool
    status: ScheduledConsentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledConsentRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledConsentRollupStatus) -> bool:
        match self.status:
            case ScheduledConsentRollupStatus.DRAFT:
                return next_ == ScheduledConsentRollupStatus.CLOSED
            case ScheduledConsentRollupStatus.PENDING:
                match next_:
                    case ScheduledConsentRollupStatus.SUSPENDED | ScheduledConsentRollupStatus.CLOSED:
                        return True
                return False
            case ScheduledConsentRollupStatus.ACTIVE:
                return next_ == ScheduledConsentRollupStatus.CLOSED
            case ScheduledConsentRollupStatus.SUSPENDED:
                return next_ == ScheduledConsentRollupStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledConsentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled consent rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled consent rollup'} {self.code}"

    def effective_value(self) -> float:
        return round(self.discount + float(self.ends_at), 2)

    def copy(self) -> ScheduledConsentRollup:
        return ScheduledConsentRollup(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            ends_at=self.ends_at,
            budget=self.budget,
            discount=self.discount,
            country=self.country,
            phone=self.phone,
            starts_at=self.starts_at,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_consent_rollup(code: str, name: str) -> ScheduledConsentRollup:
    """Starts a scheduled consent rollup in status draft."""
    return ScheduledConsentRollup(
        code=code,
        name=name,
        checksum="",
        ends_at=0,
        budget=0.0,
        discount=0.0,
        country="",
        phone="",
        starts_at=0,
        visible=False,
        status=ScheduledConsentRollupStatus.DRAFT,
    )


class ScheduledConsentRollupRule(Protocol):
    """A rule a scheduled consent rollup must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledConsentRollup) -> list[str]: ...


@dataclass
class ScheduledConsentRollupRequiredNameRule:
    message: str

    def check(self, item: ScheduledConsentRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledConsentRollupBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledConsentRollup) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ScheduledConsentRollupRequiredCountryRule:
    message: str

    def check(self, item: ScheduledConsentRollup) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledConsentRollupDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledConsentRollup) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ScheduledConsentRollupCountryLengthRule:
    max_length: int

    def check(self, item: ScheduledConsentRollup) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledConsentRollupValidator:
    """Runs every rule of a scheduled consent rollup."""

    rules: list[ScheduledConsentRollupRule]

    def validate(self, item: ScheduledConsentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledConsentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledConsentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_consent_rollup_validator() -> ScheduledConsentRollupValidator:
    return ScheduledConsentRollupValidator(
        rules=[ScheduledConsentRollupRequiredNameRule(message="scheduled consent rollup needs an entry"), ScheduledConsentRollupBudgetRangeRule(min=7.6, max=3051.0), ScheduledConsentRollupRequiredCountryRule(message="scheduled consent rollup needs an entry"), ScheduledConsentRollupDiscountRangeRule(min=5.6, max=772.9), ScheduledConsentRollupCountryLengthRule(max_length=3600)],
    )


class ScheduledConsentRollupStore(Protocol):
    """Keeps scheduled consent rollups by code."""

    def find(self, code: str) -> ScheduledConsentRollup | None: ...

    def save(self, item: ScheduledConsentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledConsentRollup]: ...


@dataclass
class MemoryScheduledConsentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledConsentRollup]
    order: list[str]

    def find(self, code: str) -> ScheduledConsentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledConsentRollup) -> None:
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

    def list(self) -> list[ScheduledConsentRollup]:
        out: list[ScheduledConsentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_consent_rollup_store() -> ScheduledConsentRollupStore:
    return MemoryScheduledConsentRollupStore(items={}, order=[])


@dataclass
class CachedScheduledConsentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledConsentRollupStore
    entries: dict[str, ScheduledConsentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledConsentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledConsentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledConsentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledConsentRollup]:
        return self.inner.list()


def new_cached_scheduled_consent_rollup_store(
    inner: MemoryScheduledConsentRollupStore,
    ttl: int,
    clock: Clock,
) -> ScheduledConsentRollupStore:
    return CachedScheduledConsentRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledConsentRollupQuery:
    """Selects scheduled consent rollups. Empty fields match all."""

    country: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledConsentRollup) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledConsentRollup]) -> list[ScheduledConsentRollup]:
        matched: list[ScheduledConsentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_consent_rollups(
    store: ScheduledConsentRollupStore,
    query: ScheduledConsentRollupQuery,
) -> list[ScheduledConsentRollup]:
    return query.apply(store.list())


@dataclass
class ScheduledConsentRollupView:
    """How screens and exports show a scheduled consent rollup."""

    code_text: str
    name: str
    checksum: str
    ends_at: str
    budget_text: str
    discount_text: str
    country: str
    phone: str
    starts_at: str
    visible_text: str
    status_label: str


def to_scheduled_consent_rollup_view(item: ScheduledConsentRollup) -> ScheduledConsentRollupView:
    return ScheduledConsentRollupView(
        code_text=item.code,
        name=item.name,
        checksum=item.checksum,
        ends_at=str(item.ends_at),
        budget_text=format(item.budget, ".2f"),
        discount_text=format(item.discount, ".2f"),
        country=item.country,
        phone=item.phone,
        starts_at=str(item.starts_at),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_consent_rollup_views(items: list[ScheduledConsentRollup]) -> list[ScheduledConsentRollupView]:
    views: list[ScheduledConsentRollupView] = []
    for item in items:
        views.append(to_scheduled_consent_rollup_view(item))
    return views


def sum_scheduled_consent_rollup_view(view: ScheduledConsentRollupView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_budget = float(view.budget_text)
    parsed_discount = float(view.discount_text)
    return float(parsed_ends_at) + parsed_budget + parsed_discount


@dataclass
class ScheduledConsentRollupReport:
    """Totals of scheduled consent rollups by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_scheduled_consent_rollup_report(
    title: str,
    items: list[ScheduledConsentRollup],
    clock: Clock,
) -> ScheduledConsentRollupReport:
    groups: dict[str, list[ScheduledConsentRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledConsentRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return ScheduledConsentRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledConsentRollupService:
    """Moves scheduled consent rollups through their life cycle and keeps a journal of what it did."""

    store: ScheduledConsentRollupStore
    validator: ScheduledConsentRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled consent rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledConsentRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled consent rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledConsentRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_scheduled_consent_rollup_service(
    store: ScheduledConsentRollupStore,
    clock: Clock,
) -> ScheduledConsentRollupService:
    return ScheduledConsentRollupService(
        store=store,
        validator=default_scheduled_consent_rollup_validator(),
        clock=clock,
        journal=[],
    )


def classify_scheduled_consent_rollup(score: float) -> str:
    """Names the band a scheduled consent rollup score falls in."""
    if score < 3.2:
        return "ok"
    if score < 9.4:
        return "watch"
    if score < 17.2:
        return "high"
    if score < 85.3:
        return "minimal"
    return "critical"


def scheduled_consent_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36961.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36961.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_consent_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
