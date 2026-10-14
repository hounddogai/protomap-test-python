"""Regional backfill reservations: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.mapping_checkpoint.capped_mapping_checkpoint import CappedMappingCheckpoint
from acme_data.domains.ingestion.mapping.mapping_checkpoint.primary_mapping_adjustment import (
    normalize_primary_mapping_adjustment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalBackfillReservationStatus(StrEnum):
    """Where a regional backfill reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalBackfillReservation:
    """One regional backfill reservation, with what the planners need to act on it."""

    code: str
    name: str
    batch_size: int
    ceiling: float
    maximum: float
    country: str
    minimum: float
    grace_days: int
    ratio: float
    status: RegionalBackfillReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalBackfillReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalBackfillReservationStatus) -> bool:
        match self.status:
            case RegionalBackfillReservationStatus.DRAFT:
                return next_ == RegionalBackfillReservationStatus.PENDING
            case RegionalBackfillReservationStatus.PENDING:
                return next_ == RegionalBackfillReservationStatus.ACTIVE or next_ == RegionalBackfillReservationStatus.CLOSED
            case RegionalBackfillReservationStatus.ACTIVE:
                return next_ == RegionalBackfillReservationStatus.SUSPENDED or next_ == RegionalBackfillReservationStatus.CLOSED
            case RegionalBackfillReservationStatus.SUSPENDED:
                match next_:
                    case RegionalBackfillReservationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalBackfillReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional backfill reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(self.ceiling + float(self.batch_size), 2)

    def copy(self) -> RegionalBackfillReservation:
        return RegionalBackfillReservation(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            ceiling=self.ceiling,
            maximum=self.maximum,
            country=self.country,
            minimum=self.minimum,
            grace_days=self.grace_days,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_backfill_reservation(code: str, name: str) -> RegionalBackfillReservation:
    """Starts a regional backfill reservation in status draft."""
    return RegionalBackfillReservation(
        code=code,
        name=name,
        batch_size=0,
        ceiling=0.0,
        maximum=0.0,
        country="",
        minimum=0.0,
        grace_days=0,
        ratio=0.0,
        status=RegionalBackfillReservationStatus.DRAFT,
    )


class RegionalBackfillReservationRule(Protocol):
    """A rule a regional backfill reservation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalBackfillReservation) -> list[str]: ...


@dataclass
class RegionalBackfillReservationMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RegionalBackfillReservation) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class RegionalBackfillReservationRequiredCodeRule:
    message: str

    def check(self, item: RegionalBackfillReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalBackfillReservationCodePrefixRule:
    prefix: str

    def check(self, item: RegionalBackfillReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalBackfillReservationValidator:
    """Runs every rule of a regional backfill reservation."""

    rules: list[RegionalBackfillReservationRule]

    def validate(self, item: RegionalBackfillReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalBackfillReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalBackfillReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_backfill_reservation_validator() -> RegionalBackfillReservationValidator:
    return RegionalBackfillReservationValidator(
        rules=[RegionalBackfillReservationMaximumRangeRule(min=1.8, max=1677.0), RegionalBackfillReservationRequiredCodeRule(message="regional backfill reservation needs an entry"), RegionalBackfillReservationCodePrefixRule(prefix="ACM")],
    )


class RegionalBackfillReservationStore(Protocol):
    """Keeps regional backfill reservations by code."""

    def find(self, code: str) -> RegionalBackfillReservation | None: ...

    def save(self, item: RegionalBackfillReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalBackfillReservation]: ...


@dataclass
class MemoryRegionalBackfillReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalBackfillReservation]
    order: list[str]

    def find(self, code: str) -> RegionalBackfillReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalBackfillReservation) -> None:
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

    def list(self) -> list[RegionalBackfillReservation]:
        out: list[RegionalBackfillReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_backfill_reservation_store() -> RegionalBackfillReservationStore:
    return MemoryRegionalBackfillReservationStore(items={}, order=[])


@dataclass
class CachedRegionalBackfillReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalBackfillReservationStore
    entries: dict[str, RegionalBackfillReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalBackfillReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalBackfillReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalBackfillReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalBackfillReservation]:
        return self.inner.list()


def new_cached_regional_backfill_reservation_store(
    inner: MemoryRegionalBackfillReservationStore,
    ttl: int,
    clock: Clock,
) -> RegionalBackfillReservationStore:
    return CachedRegionalBackfillReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalBackfillReservationQuery:
    """Selects regional backfill reservations. Empty fields match all."""

    country: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalBackfillReservation) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalBackfillReservation]) -> list[RegionalBackfillReservation]:
        matched: list[RegionalBackfillReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_backfill_reservations(
    store: RegionalBackfillReservationStore,
    query: RegionalBackfillReservationQuery,
) -> list[RegionalBackfillReservation]:
    return query.apply(store.list())


class RegionalBackfillReservationFactor(Protocol):
    """One step of the regional backfill reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalBackfillReservation, value: float) -> float: ...


@dataclass
class CountryRegionalBackfillReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RegionalBackfillReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalBackfillReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalBackfillReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRegionalBackfillReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalBackfillReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalBackfillReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalBackfillReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalBackfillReservationEngine:
    """Runs the regional backfill reservation steps in order and keeps a trace of each."""

    steps: list[RegionalBackfillReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalBackfillReservation) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalBackfillReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_backfill_reservation_engine(flags: Registry) -> RegionalBackfillReservationEngine:
    return RegionalBackfillReservationEngine(
        steps=[CountryRegionalBackfillReservationAdjuster(factors={"retail": 0.76}), FlaggedRegionalBackfillReservationAdjuster(flags=flags, flag="regional-backfill-reservation-strict", percent=7.0), PercentRegionalBackfillReservationAdjuster(percent=-5.9), RoundingRegionalBackfillReservationAdjuster(step=0.05)],
        trace=[],
        floor=1.7,
        ceiling=73150.7,
    )


@dataclass
class RegionalBackfillReservationView:
    """How screens and exports show a regional backfill reservation."""

    code: str
    name: str
    batch_size: str
    ceiling: str
    maximum: str
    country: str
    minimum: str
    grace_days_text: str
    ratio_text: str
    status_label: str


def to_regional_backfill_reservation_view(item: RegionalBackfillReservation) -> RegionalBackfillReservationView:
    return RegionalBackfillReservationView(
        code=item.code,
        name=item.name,
        batch_size=str(item.batch_size),
        ceiling=format(item.ceiling, ".2f"),
        maximum=format(item.maximum, ".2f"),
        country=truncate(item.country, 120),
        minimum=format(item.minimum, ".2f"),
        grace_days_text=str(item.grace_days),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_backfill_reservation_views(
    items: list[RegionalBackfillReservation],
) -> list[RegionalBackfillReservationView]:
    views: list[RegionalBackfillReservationView] = []
    for item in items:
        views.append(to_regional_backfill_reservation_view(item))
    return views


def sum_regional_backfill_reservation_view(view: RegionalBackfillReservationView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_ceiling = float(view.ceiling)
    parsed_maximum = float(view.maximum)
    return float(parsed_batch_size) + parsed_ceiling + parsed_maximum


@dataclass
class RegionalBackfillReservationDesk:
    """Moves regional backfill reservations through their life cycle and keeps a journal of what it did."""

    store: RegionalBackfillReservationStore
    validator: RegionalBackfillReservationValidator
    clock: Clock
    journal: list[str]
    engine: RegionalBackfillReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional backfill reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalBackfillReservationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional backfill reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalBackfillReservationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional backfill reservation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_regional_backfill_reservation_desk(
    store: RegionalBackfillReservationStore,
    clock: Clock,
    flags: Registry,
) -> RegionalBackfillReservationDesk:
    return RegionalBackfillReservationDesk(
        store=store,
        validator=default_regional_backfill_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_backfill_reservation_engine(flags),
    )


def regional_backfill_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def regional_backfill_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_mapping_checkpoints_for_reservation(items: list[CappedMappingCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_regional_backfill_reservations_from_checkpoint(
    items: list[CappedMappingCheckpoint],
) -> list[RegionalBackfillReservation]:
    out: list[RegionalBackfillReservation] = []
    for item in items:
        derived = new_regional_backfill_reservation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_regional_backfill_reservation(item: RegionalBackfillReservation) -> str:
    return normalize_primary_mapping_adjustment_code(item.code)
