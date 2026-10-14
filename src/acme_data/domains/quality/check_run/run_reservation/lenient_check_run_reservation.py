"""Lenient check run reservations: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientCheckRunReservationStatus(StrEnum):
    """Where a lenient check run reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientCheckRunReservation:
    """The record of a lenient check run reservation and its current status."""

    code: str
    label: str
    amount: float
    row_count: int
    window_days: int
    status: LenientCheckRunReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCheckRunReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientCheckRunReservationStatus) -> bool:
        match self.status:
            case LenientCheckRunReservationStatus.CREATED:
                return next_ == LenientCheckRunReservationStatus.PUBLISHED
            case LenientCheckRunReservationStatus.VALIDATED:
                return next_ == LenientCheckRunReservationStatus.PUBLISHED
            case LenientCheckRunReservationStatus.PUBLISHED:
                return next_ == LenientCheckRunReservationStatus.RETIRED
        return False

    def move_to(self, next_: LenientCheckRunReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient check run reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient check run reservation'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.row_count) - float(self.window_days), 2)

    def copy(self) -> LenientCheckRunReservation:
        return LenientCheckRunReservation(
            code=self.code,
            label=self.label,
            amount=self.amount,
            row_count=self.row_count,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_check_run_reservation(code: str, label: str) -> LenientCheckRunReservation:
    """Starts a lenient check run reservation in status created."""
    return LenientCheckRunReservation(
        code=code,
        label=label,
        amount=0.0,
        row_count=0,
        window_days=0,
        status=LenientCheckRunReservationStatus.CREATED,
    )


class LenientCheckRunReservationRule(Protocol):
    """A rule a lenient check run reservation must pass. Check returns its problems, or none."""

    def check(self, item: LenientCheckRunReservation) -> list[str]: ...


@dataclass
class LenientCheckRunReservationCodePrefixRule:
    prefix: str

    def check(self, item: LenientCheckRunReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientCheckRunReservationRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LenientCheckRunReservation) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class LenientCheckRunReservationWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientCheckRunReservation) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientCheckRunReservationValidator:
    """Runs every rule of a lenient check run reservation."""

    rules: list[LenientCheckRunReservationRule]

    def validate(self, item: LenientCheckRunReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientCheckRunReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCheckRunReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_check_run_reservation_validator() -> LenientCheckRunReservationValidator:
    return LenientCheckRunReservationValidator(
        rules=[LenientCheckRunReservationCodePrefixRule(prefix="X"), LenientCheckRunReservationRowCountRangeRule(min=16, max=255), LenientCheckRunReservationWindowDaysRangeRule(min=32, max=255)],
    )


class LenientCheckRunReservationStore(Protocol):
    """Keeps lenient check run reservations by code."""

    def find(self, code: str) -> LenientCheckRunReservation | None: ...

    def save(self, item: LenientCheckRunReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCheckRunReservation]: ...


@dataclass
class MemoryLenientCheckRunReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCheckRunReservation]
    order: list[str]

    def find(self, code: str) -> LenientCheckRunReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCheckRunReservation) -> None:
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

    def list(self) -> list[LenientCheckRunReservation]:
        out: list[LenientCheckRunReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_check_run_reservation_store() -> LenientCheckRunReservationStore:
    return MemoryLenientCheckRunReservationStore(items={}, order=[])


@dataclass
class CachedLenientCheckRunReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCheckRunReservationStore
    entries: dict[str, LenientCheckRunReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCheckRunReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCheckRunReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCheckRunReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCheckRunReservation]:
        return self.inner.list()


def new_cached_lenient_check_run_reservation_store(
    inner: MemoryLenientCheckRunReservationStore,
    ttl: int,
    clock: Clock,
) -> LenientCheckRunReservationStore:
    return CachedLenientCheckRunReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCheckRunReservationQuery:
    """Selects lenient check run reservations. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCheckRunReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCheckRunReservation]) -> list[LenientCheckRunReservation]:
        matched: list[LenientCheckRunReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_check_run_reservations(
    store: LenientCheckRunReservationStore,
    query: LenientCheckRunReservationQuery,
) -> list[LenientCheckRunReservation]:
    return query.apply(store.list())


@dataclass
class LenientCheckRunReservationView:
    """How screens and exports show a lenient check run reservation."""

    code: str
    label: str
    amount_text: str
    row_count: str
    window_days: str
    status_label: str


def to_lenient_check_run_reservation_view(item: LenientCheckRunReservation) -> LenientCheckRunReservationView:
    return LenientCheckRunReservationView(
        code=item.code,
        label=truncate(item.label, 40),
        amount_text=format(item.amount, ".2f"),
        row_count=str(item.row_count),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_check_run_reservation_views(
    items: list[LenientCheckRunReservation],
) -> list[LenientCheckRunReservationView]:
    views: list[LenientCheckRunReservationView] = []
    for item in items:
        views.append(to_lenient_check_run_reservation_view(item))
    return views


def sum_lenient_check_run_reservation_view(view: LenientCheckRunReservationView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_row_count = int(view.row_count)
    parsed_window_days = int(view.window_days)
    return parsed_amount + float(parsed_row_count) + float(parsed_window_days)


@dataclass
class LenientCheckRunReservationReport:
    """Totals of lenient check run reservations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_lenient_check_run_reservation_report(
    title: str,
    items: list[LenientCheckRunReservation],
    clock: Clock,
) -> LenientCheckRunReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientCheckRunReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientCheckRunReservationManager:
    """Moves lenient check run reservations through their life cycle and keeps a journal of what it did."""

    store: LenientCheckRunReservationStore
    validator: LenientCheckRunReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient check run reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientCheckRunReservationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient check run reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientCheckRunReservationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_lenient_check_run_reservation_manager(
    store: LenientCheckRunReservationStore,
    clock: Clock,
) -> LenientCheckRunReservationManager:
    return LenientCheckRunReservationManager(
        store=store,
        validator=default_lenient_check_run_reservation_validator(),
        clock=clock,
        journal=[],
    )


def normalize_lenient_check_run_reservation_code(code: str) -> str:
    """Puts a lenient check run reservation code in its canonical LCRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCRR-"):
        return clean
    return f"LCRR-{clean.replace(' ', '-')}"


def lenient_check_run_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24694.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24694.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_check_run_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_lenient_check_run_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-check-run-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
