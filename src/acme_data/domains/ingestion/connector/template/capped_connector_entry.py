"""Capped connector entries: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.reservation.regional_backfill_reservation import (
    RegionalBackfillReservation,
    regional_backfill_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedConnectorEntryStatus(StrEnum):
    """Where a capped connector entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedConnectorEntry:
    """A capped connector entry. Its code is unique within a tenant."""

    code: str
    label: str
    bytes_scanned: int
    maximum: float
    region: str
    weight: float
    revision: int
    status: CappedConnectorEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedConnectorEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedConnectorEntryStatus) -> bool:
        match self.status:
            case CappedConnectorEntryStatus.CREATED:
                return next_ == CappedConnectorEntryStatus.VALIDATED or next_ == CappedConnectorEntryStatus.RETIRED
            case CappedConnectorEntryStatus.VALIDATED:
                return next_ == CappedConnectorEntryStatus.RETIRED
            case CappedConnectorEntryStatus.PUBLISHED:
                return next_ == CappedConnectorEntryStatus.RETIRED
        return False

    def move_to(self, next_: CappedConnectorEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped connector entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(self.maximum * self.weight, 2)

    def copy(self) -> CappedConnectorEntry:
        return CappedConnectorEntry(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            maximum=self.maximum,
            region=self.region,
            weight=self.weight,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_connector_entry(code: str, label: str) -> CappedConnectorEntry:
    """Starts a capped connector entry in status created."""
    return CappedConnectorEntry(
        code=code,
        label=label,
        bytes_scanned=0,
        maximum=0.0,
        region="",
        weight=0.0,
        revision=0,
        status=CappedConnectorEntryStatus.CREATED,
    )


class CappedConnectorEntryRule(Protocol):
    """A rule a capped connector entry must pass. Check returns its problems, or none."""

    def check(self, item: CappedConnectorEntry) -> list[str]: ...


@dataclass
class CappedConnectorEntryAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CappedConnectorEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class CappedConnectorEntryRequiredCodeRule:
    message: str

    def check(self, item: CappedConnectorEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConnectorEntryMaximumRangeRule:
    min: float
    max: float

    def check(self, item: CappedConnectorEntry) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class CappedConnectorEntryValidator:
    """Runs every rule of a capped connector entry."""

    rules: list[CappedConnectorEntryRule]

    def validate(self, item: CappedConnectorEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedConnectorEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedConnectorEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_connector_entry_validator() -> CappedConnectorEntryValidator:
    return CappedConnectorEntryValidator(
        rules=[CappedConnectorEntryAllowedLabelRule(allowed=["tiered", "scheduled", "primary"]), CappedConnectorEntryRequiredCodeRule(message="capped connector entry needs an entry"), CappedConnectorEntryMaximumRangeRule(min=5.0, max=783.0)],
    )


class CappedConnectorEntryStore(Protocol):
    """Keeps capped connector entries by code."""

    def find(self, code: str) -> CappedConnectorEntry | None: ...

    def save(self, item: CappedConnectorEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedConnectorEntry]: ...


@dataclass
class MemoryCappedConnectorEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedConnectorEntry]
    order: list[str]

    def find(self, code: str) -> CappedConnectorEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedConnectorEntry) -> None:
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

    def list(self) -> list[CappedConnectorEntry]:
        out: list[CappedConnectorEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_connector_entry_store() -> CappedConnectorEntryStore:
    return MemoryCappedConnectorEntryStore(items={}, order=[])


@dataclass
class CachedCappedConnectorEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedConnectorEntryStore
    entries: dict[str, CappedConnectorEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedConnectorEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedConnectorEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedConnectorEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedConnectorEntry]:
        return self.inner.list()


def new_cached_capped_connector_entry_store(
    inner: MemoryCappedConnectorEntryStore,
    ttl: int,
    clock: Clock,
) -> CappedConnectorEntryStore:
    return CachedCappedConnectorEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedConnectorEntryQuery:
    """Selects capped connector entries. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedConnectorEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedConnectorEntry]) -> list[CappedConnectorEntry]:
        matched: list[CappedConnectorEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_connector_entries(
    store: CappedConnectorEntryStore,
    query: CappedConnectorEntryQuery,
) -> list[CappedConnectorEntry]:
    return query.apply(store.list())


class CappedConnectorEntryFactor(Protocol):
    """One step of the capped connector entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedConnectorEntry, value: float) -> float: ...


@dataclass
class RoundingCappedConnectorEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedConnectorEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedConnectorEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedConnectorEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedConnectorEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedConnectorEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCappedConnectorEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedConnectorEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedConnectorEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedConnectorEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedConnectorEntryWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: CappedConnectorEntry, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class CappedConnectorEntryEngine:
    """Runs the capped connector entry steps in order and keeps a trace of each."""

    steps: list[CappedConnectorEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedConnectorEntry) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[CappedConnectorEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_connector_entry_engine(flags: Registry) -> CappedConnectorEntryEngine:
    return CappedConnectorEntryEngine(
        steps=[RoundingCappedConnectorEntryAdjuster(step=0.1), FlaggedCappedConnectorEntryAdjuster(flags=flags, flag="capped-connector-entry-seasonal", percent=-6.4), TieredCappedConnectorEntryAdjuster(bounds=[5792.0, 7736.0], rates=[1.14, 0.93]), PercentCappedConnectorEntryAdjuster(percent=23.6), MinimumCappedConnectorEntryAdjuster(minimum=43.7), CappedConnectorEntryWeightOffsetAdjuster(weight=1.49)],
        trace=[],
        floor=4.8,
        ceiling=25971.6,
    )


@dataclass
class CappedConnectorEntryView:
    """How screens and exports show a capped connector entry."""

    code_text: str
    label: str
    bytes_scanned: str
    maximum_text: str
    region: str
    weight_text: str
    revision: str
    status_label: str


def to_capped_connector_entry_view(item: CappedConnectorEntry) -> CappedConnectorEntryView:
    return CappedConnectorEntryView(
        code_text=item.code,
        label=item.label,
        bytes_scanned=str(item.bytes_scanned),
        maximum_text=format(item.maximum, ".2f"),
        region=truncate(item.region, 120),
        weight_text=format(item.weight, ".2f"),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_capped_connector_entry_views(items: list[CappedConnectorEntry]) -> list[CappedConnectorEntryView]:
    views: list[CappedConnectorEntryView] = []
    for item in items:
        views.append(to_capped_connector_entry_view(item))
    return views


def sum_capped_connector_entry_view(view: CappedConnectorEntryView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_maximum = float(view.maximum_text)
    parsed_weight = float(view.weight_text)
    return float(parsed_bytes_scanned) + parsed_maximum + parsed_weight


@dataclass
class CappedConnectorEntryService:
    """Moves capped connector entries through their life cycle and keeps a journal of what it did."""

    store: CappedConnectorEntryStore
    validator: CappedConnectorEntryValidator
    clock: Clock
    journal: list[str]
    engine: CappedConnectorEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped connector entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedConnectorEntryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped connector entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedConnectorEntryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped connector entry {code} not found")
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


def new_capped_connector_entry_service(
    store: CappedConnectorEntryStore,
    clock: Clock,
    flags: Registry,
) -> CappedConnectorEntryService:
    return CappedConnectorEntryService(
        store=store,
        validator=default_capped_connector_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_connector_entry_engine(flags),
    )


def capped_connector_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62245.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62245.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_capped_connector_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_capped_connector_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-connector-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_connector_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_regional_backfill_reservations_for_entry(
    items: list[RegionalBackfillReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_capped_connector_entries_from_reservation(
    items: list[RegionalBackfillReservation],
) -> list[CappedConnectorEntry]:
    out: list[CappedConnectorEntry] = []
    for item in items:
        derived = new_capped_connector_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_capped_connector_entry(item: CappedConnectorEntry) -> str:
    return regional_backfill_reservation_bucket(item.weighted_exposure())
