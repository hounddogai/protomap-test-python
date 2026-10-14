"""Fallback check run reservations: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackCheckRunReservationStatus(StrEnum):
    """Where a fallback check run reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackCheckRunReservation:
    """A fallback check run reservation. Its code is unique within a tenant."""

    code: str
    name: str
    sample_rate: float
    rate: float
    grace_days: int
    ends_at: int
    source: str
    updated_at: int
    status: FallbackCheckRunReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCheckRunReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackCheckRunReservationStatus) -> bool:
        match self.status:
            case FallbackCheckRunReservationStatus.CREATED:
                match next_:
                    case FallbackCheckRunReservationStatus.VALIDATED | FallbackCheckRunReservationStatus.PUBLISHED:
                        return True
                return False
            case FallbackCheckRunReservationStatus.VALIDATED:
                return next_ == FallbackCheckRunReservationStatus.PUBLISHED or next_ == FallbackCheckRunReservationStatus.RETIRED
            case FallbackCheckRunReservationStatus.PUBLISHED:
                return next_ == FallbackCheckRunReservationStatus.RETIRED
        return False

    def move_to(self, next_: FallbackCheckRunReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback check run reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_value(self) -> float:
        return round(self.sample_rate * float(self.updated_at), 2)

    def copy(self) -> FallbackCheckRunReservation:
        return FallbackCheckRunReservation(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            rate=self.rate,
            grace_days=self.grace_days,
            ends_at=self.ends_at,
            source=self.source,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_check_run_reservation(code: str, name: str) -> FallbackCheckRunReservation:
    """Starts a fallback check run reservation in status created."""
    return FallbackCheckRunReservation(
        code=code,
        name=name,
        sample_rate=0.0,
        rate=0.0,
        grace_days=0,
        ends_at=0,
        source="",
        updated_at=0,
        status=FallbackCheckRunReservationStatus.CREATED,
    )


class FallbackCheckRunReservationRule(Protocol):
    """A rule a fallback check run reservation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCheckRunReservation) -> list[str]: ...


@dataclass
class FallbackCheckRunReservationCodeLengthRule:
    max_length: int

    def check(self, item: FallbackCheckRunReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCheckRunReservationRateRangeRule:
    min: float
    max: float

    def check(self, item: FallbackCheckRunReservation) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCheckRunReservationCodePrefixRule:
    prefix: str

    def check(self, item: FallbackCheckRunReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackCheckRunReservationValidator:
    """Runs every rule of a fallback check run reservation."""

    rules: list[FallbackCheckRunReservationRule]

    def validate(self, item: FallbackCheckRunReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackCheckRunReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCheckRunReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_check_run_reservation_validator() -> FallbackCheckRunReservationValidator:
    return FallbackCheckRunReservationValidator(
        rules=[FallbackCheckRunReservationCodeLengthRule(max_length=255), FallbackCheckRunReservationRateRangeRule(min=9.9, max=2825.3), FallbackCheckRunReservationCodePrefixRule(prefix="REF")],
    )


class FallbackCheckRunReservationStore(Protocol):
    """Keeps fallback check run reservations by code."""

    def find(self, code: str) -> FallbackCheckRunReservation | None: ...

    def save(self, item: FallbackCheckRunReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCheckRunReservation]: ...


@dataclass
class MemoryFallbackCheckRunReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCheckRunReservation]
    order: list[str]

    def find(self, code: str) -> FallbackCheckRunReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCheckRunReservation) -> None:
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

    def list(self) -> list[FallbackCheckRunReservation]:
        out: list[FallbackCheckRunReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_check_run_reservation_store() -> FallbackCheckRunReservationStore:
    return MemoryFallbackCheckRunReservationStore(items={}, order=[])


@dataclass
class CachedFallbackCheckRunReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCheckRunReservationStore
    entries: dict[str, FallbackCheckRunReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCheckRunReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCheckRunReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCheckRunReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCheckRunReservation]:
        return self.inner.list()


def new_cached_fallback_check_run_reservation_store(
    inner: MemoryFallbackCheckRunReservationStore,
    ttl: int,
    clock: Clock,
) -> FallbackCheckRunReservationStore:
    return CachedFallbackCheckRunReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCheckRunReservationQuery:
    """Selects fallback check run reservations. Empty fields match all."""

    source: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCheckRunReservation) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCheckRunReservation]) -> list[FallbackCheckRunReservation]:
        matched: list[FallbackCheckRunReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_check_run_reservations(
    store: FallbackCheckRunReservationStore,
    query: FallbackCheckRunReservationQuery,
) -> list[FallbackCheckRunReservation]:
    return query.apply(store.list())


@dataclass
class FallbackCheckRunReservationView:
    """How screens and exports show a fallback check run reservation."""

    code: str
    name_text: str
    sample_rate_text: str
    rate: str
    grace_days: str
    ends_at_text: str
    source: str
    updated_at: str
    status_label: str


def to_fallback_check_run_reservation_view(item: FallbackCheckRunReservation) -> FallbackCheckRunReservationView:
    return FallbackCheckRunReservationView(
        code=item.code,
        name_text=truncate(item.name, 80),
        sample_rate_text=format(item.sample_rate, ".2f"),
        rate=format(item.rate, ".2f"),
        grace_days=str(item.grace_days),
        ends_at_text=str(item.ends_at),
        source=truncate(item.source, 80),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_check_run_reservation_views(
    items: list[FallbackCheckRunReservation],
) -> list[FallbackCheckRunReservationView]:
    views: list[FallbackCheckRunReservationView] = []
    for item in items:
        views.append(to_fallback_check_run_reservation_view(item))
    return views


def sum_fallback_check_run_reservation_view(view: FallbackCheckRunReservationView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_rate = float(view.rate)
    parsed_grace_days = int(view.grace_days)
    return parsed_sample_rate + parsed_rate + float(parsed_grace_days)


@dataclass
class FallbackCheckRunReservationReport:
    """Totals of fallback check run reservations by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_fallback_check_run_reservation_report(
    title: str,
    items: list[FallbackCheckRunReservation],
    clock: Clock,
) -> FallbackCheckRunReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackCheckRunReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackCheckRunReservationService:
    """Moves fallback check run reservations through their life cycle and keeps a journal of what it did."""

    store: FallbackCheckRunReservationStore
    validator: FallbackCheckRunReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback check run reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackCheckRunReservationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback check run reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackCheckRunReservationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_fallback_check_run_reservation_service(
    store: FallbackCheckRunReservationStore,
    clock: Clock,
) -> FallbackCheckRunReservationService:
    return FallbackCheckRunReservationService(
        store=store,
        validator=default_fallback_check_run_reservation_validator(),
        clock=clock,
        journal=[],
    )


def fallback_check_run_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75139.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75139.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_fallback_check_run_reservation_code(code: str) -> str:
    """Puts a fallback check run reservation code in its canonical FCRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCRR-"):
        return clean
    return f"FCRR-{clean.replace(' ', '-')}"


def fallback_check_run_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_fallback_check_run_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-check-run-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
