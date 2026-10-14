"""Sync run reservations: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.quota.adaptive_backfill_override import adaptive_backfill_override_weight
from acme_data.domains.ingestion.backfill.quota.global_backfill_proposal import GlobalBackfillProposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SyncRunReservationStatus(StrEnum):
    """Where a sync run reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SyncRunReservation:
    """One sync run reservation, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    version: int
    maximum: float
    status: SyncRunReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SyncRunReservationStatus) -> bool:
        match self.status:
            case SyncRunReservationStatus.OPEN:
                return next_ == SyncRunReservationStatus.ARCHIVED
            case SyncRunReservationStatus.IN_REVIEW:
                return next_ == SyncRunReservationStatus.ARCHIVED
            case SyncRunReservationStatus.RESOLVED:
                match next_:
                    case SyncRunReservationStatus.REOPENED:
                        return True
                return False
            case SyncRunReservationStatus.REOPENED:
                match next_:
                    case SyncRunReservationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_value(self) -> float:
        return round(float(self.version) - self.maximum, 2)

    def copy(self) -> SyncRunReservation:
        return SyncRunReservation(
            code=self.code,
            name=self.name,
            locale=self.locale,
            version=self.version,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_sync_run_reservation(code: str, name: str) -> SyncRunReservation:
    """Starts a sync run reservation in status open."""
    return SyncRunReservation(
        code=code,
        name=name,
        locale="",
        version=0,
        maximum=0.0,
        status=SyncRunReservationStatus.OPEN,
    )


class SyncRunReservationRule(Protocol):
    """A rule a sync run reservation must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunReservation) -> list[str]: ...


@dataclass
class SyncRunReservationRequiredNameRule:
    message: str

    def check(self, item: SyncRunReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunReservationCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunReservationVersionRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunReservation) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunReservationCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunReservationValidator:
    """Runs every rule of a sync run reservation."""

    rules: list[SyncRunReservationRule]

    def validate(self, item: SyncRunReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_reservation_validator() -> SyncRunReservationValidator:
    return SyncRunReservationValidator(
        rules=[SyncRunReservationRequiredNameRule(message="sync run reservation needs this field"), SyncRunReservationCodePrefixRule(prefix="X"), SyncRunReservationVersionRangeRule(min=16, max=64), SyncRunReservationCodeLengthRule(max_length=64)],
    )


class SyncRunReservationStore(Protocol):
    """Keeps sync run reservations by code."""

    def find(self, code: str) -> SyncRunReservation | None: ...

    def save(self, item: SyncRunReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunReservation]: ...


@dataclass
class MemorySyncRunReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunReservation]
    order: list[str]

    def find(self, code: str) -> SyncRunReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunReservation) -> None:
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

    def list(self) -> list[SyncRunReservation]:
        out: list[SyncRunReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_reservation_store() -> SyncRunReservationStore:
    return MemorySyncRunReservationStore(items={}, order=[])


@dataclass
class CachedSyncRunReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunReservationStore
    entries: dict[str, SyncRunReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunReservation]:
        return self.inner.list()


def new_cached_sync_run_reservation_store(
    inner: MemorySyncRunReservationStore,
    ttl: int,
    clock: Clock,
) -> SyncRunReservationStore:
    return CachedSyncRunReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SyncRunReservationQuery:
    """Selects sync run reservations. Empty fields match all."""

    locale: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunReservation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunReservation]) -> list[SyncRunReservation]:
        matched: list[SyncRunReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_reservations(
    store: SyncRunReservationStore,
    query: SyncRunReservationQuery,
) -> list[SyncRunReservation]:
    return query.apply(store.list())


class SyncRunReservationFactor(Protocol):
    """One step of the sync run reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunReservation, value: float) -> float: ...


@dataclass
class PercentSyncRunReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSyncRunReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSyncRunReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SyncRunReservationMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: SyncRunReservation, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class SyncRunReservationEngine:
    """Runs the sync run reservation steps in order and keeps a trace of each."""

    steps: list[SyncRunReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SyncRunReservation) -> float:
        current = item.effective_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_sync_run_reservation_engine(flags: Registry) -> SyncRunReservationEngine:
    return SyncRunReservationEngine(
        steps=[PercentSyncRunReservationAdjuster(percent=7.7), TieredSyncRunReservationAdjuster(bounds=[1386.0, 4686.0, 5141.0, 9409.0], rates=[1.14, 0.83, 1.18, 1.12]), FlaggedSyncRunReservationAdjuster(flags=flags, flag="sync-run-reservation-lenient", percent=-4.3), SyncRunReservationMaximumOffsetAdjuster(weight=0.72)],
        trace=[],
        floor=1.6,
        ceiling=78419.6,
    )


@dataclass
class SyncRunReservationView:
    """How screens and exports show a sync run reservation."""

    code_text: str
    name: str
    locale: str
    version: str
    maximum_text: str
    status_label: str


def to_sync_run_reservation_view(item: SyncRunReservation) -> SyncRunReservationView:
    return SyncRunReservationView(
        code_text=truncate(item.code, 80),
        name=item.name,
        locale=item.locale,
        version=str(item.version),
        maximum_text=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_reservation_views(items: list[SyncRunReservation]) -> list[SyncRunReservationView]:
    views: list[SyncRunReservationView] = []
    for item in items:
        views.append(to_sync_run_reservation_view(item))
    return views


def sum_sync_run_reservation_view(view: SyncRunReservationView) -> float:
    parsed_version = int(view.version)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_version) + parsed_maximum


@dataclass
class SyncRunReservationReport:
    """Totals of sync run reservations by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_sync_run_reservation_report(
    title: str,
    items: list[SyncRunReservation],
    clock: Clock,
) -> SyncRunReservationReport:
    groups: dict[str, list[SyncRunReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SyncRunReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return SyncRunReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SyncRunReservationCoordinator:
    """Moves sync run reservations through their life cycle and keeps a journal of what it did."""

    store: SyncRunReservationStore
    validator: SyncRunReservationValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunReservationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunReservationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run reservation {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_sync_run_reservation_coordinator(
    store: SyncRunReservationStore,
    clock: Clock,
    flags: Registry,
) -> SyncRunReservationCoordinator:
    return SyncRunReservationCoordinator(
        store=store,
        validator=default_sync_run_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_reservation_engine(flags),
    )


def classify_sync_run_reservation(score: float) -> str:
    """Names the band a sync run reservation score falls in."""
    if score < 25.1:
        return "low"
    if score < 83.4:
        return "watch"
    return "minimal"


def sync_run_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def sync_run_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7657.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7657.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_sync_run_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_backfill_proposals_for_reservation(items: list[GlobalBackfillProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_sync_run_reservations_from_proposal(items: list[GlobalBackfillProposal]) -> list[SyncRunReservation]:
    out: list[SyncRunReservation] = []
    for item in items:
        derived = new_sync_run_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_sync_run_reservation(item: SyncRunReservation) -> float:
    return adaptive_backfill_override_weight(5, True)
