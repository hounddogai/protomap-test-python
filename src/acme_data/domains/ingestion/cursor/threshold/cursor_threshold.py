"""Cursor thresholds: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CursorThresholdStatus(StrEnum):
    """Where a cursor threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CursorThreshold:
    """One cursor threshold, with what the planners need to act on it."""

    code: str
    name: str
    ceiling: float
    timezone: str
    country: str
    rate: float
    budget: float
    maximum: float
    freshness_hours: int
    created_at: int
    model_id: str
    status: CursorThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CursorThresholdStatus) -> bool:
        match self.status:
            case CursorThresholdStatus.PROPOSED:
                match next_:
                    case CursorThresholdStatus.REJECTED | CursorThresholdStatus.WITHDRAWN:
                        return True
                return False
            case CursorThresholdStatus.APPROVED:
                return next_ == CursorThresholdStatus.REJECTED or next_ == CursorThresholdStatus.WITHDRAWN
            case CursorThresholdStatus.REJECTED:
                return next_ == CursorThresholdStatus.WITHDRAWN
        return False

    def move_to(self, next_: CursorThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(self.budget - self.ceiling, 2)

    def copy(self) -> CursorThreshold:
        return CursorThreshold(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            timezone=self.timezone,
            country=self.country,
            rate=self.rate,
            budget=self.budget,
            maximum=self.maximum,
            freshness_hours=self.freshness_hours,
            created_at=self.created_at,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cursor_threshold(code: str, name: str) -> CursorThreshold:
    """Starts a cursor threshold in status proposed."""
    return CursorThreshold(
        code=code,
        name=name,
        ceiling=0.0,
        timezone="",
        country="",
        rate=0.0,
        budget=0.0,
        maximum=0.0,
        freshness_hours=0,
        created_at=0,
        model_id="",
        status=CursorThresholdStatus.PROPOSED,
    )


class CursorThresholdRule(Protocol):
    """A rule a cursor threshold must pass. Check returns its problems, or none."""

    def check(self, item: CursorThreshold) -> list[str]: ...


@dataclass
class CursorThresholdRequiredNameRule:
    message: str

    def check(self, item: CursorThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorThresholdAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: CursorThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is too long"]
        return []


@dataclass
class CursorThresholdRequiredTimezoneRule:
    message: str

    def check(self, item: CursorThreshold) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorThresholdCountryLengthRule:
    max_length: int

    def check(self, item: CursorThreshold) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorThresholdBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CursorThreshold) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class CursorThresholdNameLengthRule:
    max_length: int

    def check(self, item: CursorThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorThresholdValidator:
    """Runs every rule of a cursor threshold."""

    rules: list[CursorThresholdRule]

    def validate(self, item: CursorThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_threshold_validator() -> CursorThresholdValidator:
    return CursorThresholdValidator(
        rules=[CursorThresholdRequiredNameRule(message="cursor threshold needs a value"), CursorThresholdAllowedModelIdRule(allowed=["primary", "scheduled", "scheduled"]), CursorThresholdRequiredTimezoneRule(message="cursor threshold needs a value"), CursorThresholdCountryLengthRule(max_length=120), CursorThresholdBudgetRangeRule(min=2.2, max=1404.2), CursorThresholdNameLengthRule(max_length=1000)],
    )


class CursorThresholdStore(Protocol):
    """Keeps cursor thresholds by code."""

    def find(self, code: str) -> CursorThreshold | None: ...

    def save(self, item: CursorThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorThreshold]: ...


@dataclass
class MemoryCursorThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorThreshold]
    order: list[str]

    def find(self, code: str) -> CursorThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorThreshold) -> None:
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

    def list(self) -> list[CursorThreshold]:
        out: list[CursorThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_threshold_store() -> CursorThresholdStore:
    return MemoryCursorThresholdStore(items={}, order=[])


@dataclass
class CachedCursorThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorThresholdStore
    entries: dict[str, CursorThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorThreshold]:
        return self.inner.list()


def new_cached_cursor_threshold_store(
    inner: MemoryCursorThresholdStore,
    ttl: int,
    clock: Clock,
) -> CursorThresholdStore:
    return CachedCursorThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorThresholdQuery:
    """Selects cursor thresholds. Empty fields match all."""

    country: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorThreshold) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorThreshold]) -> list[CursorThreshold]:
        matched: list[CursorThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_thresholds(store: CursorThresholdStore, query: CursorThresholdQuery) -> list[CursorThreshold]:
    return query.apply(store.list())


@dataclass
class CursorThresholdView:
    """How screens and exports show a cursor threshold."""

    code_text: str
    name: str
    ceiling_text: str
    timezone: str
    country: str
    rate_text: str
    budget_text: str
    maximum_text: str
    freshness_hours_text: str
    created_at: str
    model_id: str
    status_label: str


def to_cursor_threshold_view(item: CursorThreshold) -> CursorThresholdView:
    return CursorThresholdView(
        code_text=truncate(item.code, 64),
        name=truncate(item.name, 40),
        ceiling_text=format(item.ceiling, ".2f"),
        timezone=item.timezone,
        country=item.country,
        rate_text=format(item.rate, ".2f"),
        budget_text=format(item.budget, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        created_at=str(item.created_at),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_cursor_threshold_views(items: list[CursorThreshold]) -> list[CursorThresholdView]:
    views: list[CursorThresholdView] = []
    for item in items:
        views.append(to_cursor_threshold_view(item))
    return views


def sum_cursor_threshold_view(view: CursorThresholdView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_rate = float(view.rate_text)
    parsed_budget = float(view.budget_text)
    return parsed_ceiling + parsed_rate + parsed_budget


@dataclass
class CursorThresholdReport:
    """Totals of cursor thresholds by country."""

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


def build_cursor_threshold_report(title: str, items: list[CursorThreshold], clock: Clock) -> CursorThresholdReport:
    groups: dict[str, list[CursorThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return CursorThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CursorThresholdManager:
    """Moves cursor thresholds through their life cycle and keeps a journal of what it did."""

    store: CursorThresholdStore
    validator: CursorThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorThresholdStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorThresholdStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cursor_threshold_manager(store: CursorThresholdStore, clock: Clock) -> CursorThresholdManager:
    return CursorThresholdManager(
        store=store,
        validator=default_cursor_threshold_validator(),
        clock=clock,
        journal=[],
    )


def cursor_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def cursor_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def merge_cursor_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
