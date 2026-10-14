"""Adaptive guardrail windows: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveGuardrailWindowStatus(StrEnum):
    """Where a adaptive guardrail window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveGuardrailWindow:
    """A adaptive guardrail window. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    currency: str
    limit: int
    summary: str
    timezone: str
    rate: float
    attempts: int
    status: AdaptiveGuardrailWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGuardrailWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGuardrailWindowStatus) -> bool:
        match self.status:
            case AdaptiveGuardrailWindowStatus.PLANNED:
                match next_:
                    case AdaptiveGuardrailWindowStatus.IN_PROGRESS | AdaptiveGuardrailWindowStatus.COMPLETED:
                        return True
                return False
            case AdaptiveGuardrailWindowStatus.SCHEDULED:
                match next_:
                    case AdaptiveGuardrailWindowStatus.COMPLETED:
                        return True
                return False
            case AdaptiveGuardrailWindowStatus.IN_PROGRESS:
                return next_ == AdaptiveGuardrailWindowStatus.CANCELLED
            case AdaptiveGuardrailWindowStatus.COMPLETED:
                return next_ == AdaptiveGuardrailWindowStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveGuardrailWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive guardrail window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive guardrail window'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.limit) + self.rate, 2)

    def copy(self) -> AdaptiveGuardrailWindow:
        return AdaptiveGuardrailWindow(
            code=self.code,
            title=self.title,
            channel=self.channel,
            currency=self.currency,
            limit=self.limit,
            summary=self.summary,
            timezone=self.timezone,
            rate=self.rate,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_guardrail_window(code: str, title: str) -> AdaptiveGuardrailWindow:
    """Starts a adaptive guardrail window in status planned."""
    return AdaptiveGuardrailWindow(
        code=code,
        title=title,
        channel="",
        currency="",
        limit=0,
        summary="",
        timezone="",
        rate=0.0,
        attempts=0,
        status=AdaptiveGuardrailWindowStatus.PLANNED,
    )


class AdaptiveGuardrailWindowRule(Protocol):
    """A rule a adaptive guardrail window must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveGuardrailWindow) -> list[str]: ...


@dataclass
class AdaptiveGuardrailWindowAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveGuardrailWindow) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveGuardrailWindowLimitRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveGuardrailWindow) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveGuardrailWindowRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveGuardrailWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGuardrailWindowRequiredCurrencyRule:
    message: str

    def check(self, item: AdaptiveGuardrailWindow) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGuardrailWindowAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: AdaptiveGuardrailWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is above maximum"]
        return []


@dataclass
class AdaptiveGuardrailWindowValidator:
    """Runs every rule of a adaptive guardrail window."""

    rules: list[AdaptiveGuardrailWindowRule]

    def validate(self, item: AdaptiveGuardrailWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveGuardrailWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveGuardrailWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_guardrail_window_validator() -> AdaptiveGuardrailWindowValidator:
    return AdaptiveGuardrailWindowValidator(
        rules=[AdaptiveGuardrailWindowAttemptsRangeRule(min=80, max=80), AdaptiveGuardrailWindowLimitRangeRule(min=32, max=120), AdaptiveGuardrailWindowRequiredCodeRule(message="adaptive guardrail window needs this field"), AdaptiveGuardrailWindowRequiredCurrencyRule(message="adaptive guardrail window needs a value"), AdaptiveGuardrailWindowAllowedCurrencyRule(allowed=[])],
    )


class AdaptiveGuardrailWindowStore(Protocol):
    """Keeps adaptive guardrail windows by code."""

    def find(self, code: str) -> AdaptiveGuardrailWindow | None: ...

    def save(self, item: AdaptiveGuardrailWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveGuardrailWindow]: ...


@dataclass
class MemoryAdaptiveGuardrailWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveGuardrailWindow]
    order: list[str]

    def find(self, code: str) -> AdaptiveGuardrailWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveGuardrailWindow) -> None:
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

    def list(self) -> list[AdaptiveGuardrailWindow]:
        out: list[AdaptiveGuardrailWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_guardrail_window_store() -> AdaptiveGuardrailWindowStore:
    return MemoryAdaptiveGuardrailWindowStore(items={}, order=[])


@dataclass
class CachedAdaptiveGuardrailWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveGuardrailWindowStore
    entries: dict[str, AdaptiveGuardrailWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveGuardrailWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveGuardrailWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveGuardrailWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveGuardrailWindow]:
        return self.inner.list()


def new_cached_adaptive_guardrail_window_store(
    inner: MemoryAdaptiveGuardrailWindowStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveGuardrailWindowStore:
    return CachedAdaptiveGuardrailWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveGuardrailWindowQuery:
    """Selects adaptive guardrail windows. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveGuardrailWindow) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveGuardrailWindow]) -> list[AdaptiveGuardrailWindow]:
        matched: list[AdaptiveGuardrailWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_guardrail_windows(
    store: AdaptiveGuardrailWindowStore,
    query: AdaptiveGuardrailWindowQuery,
) -> list[AdaptiveGuardrailWindow]:
    return query.apply(store.list())


@dataclass
class AdaptiveGuardrailWindowReport:
    """Totals of adaptive guardrail windows by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_adaptive_guardrail_window_report(
    title: str,
    items: list[AdaptiveGuardrailWindow],
    clock: Clock,
) -> AdaptiveGuardrailWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveGuardrailWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveGuardrailWindowManager:
    """Moves adaptive guardrail windows through their life cycle and keeps a journal of what it did."""

    store: AdaptiveGuardrailWindowStore
    validator: AdaptiveGuardrailWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive guardrail window {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveGuardrailWindowStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive guardrail window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveGuardrailWindowStatus.CANCELLED)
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


def new_adaptive_guardrail_window_manager(
    store: AdaptiveGuardrailWindowStore,
    clock: Clock,
) -> AdaptiveGuardrailWindowManager:
    return AdaptiveGuardrailWindowManager(
        store=store,
        validator=default_adaptive_guardrail_window_validator(),
        clock=clock,
        journal=[],
    )


def normalize_adaptive_guardrail_window_code(code: str) -> str:
    """Puts a adaptive guardrail window code in its canonical AGW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AGW-"):
        return clean
    return f"AGW-{clean.replace(' ', '-')}"


def adaptive_guardrail_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def adaptive_guardrail_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_adaptive_guardrail_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
