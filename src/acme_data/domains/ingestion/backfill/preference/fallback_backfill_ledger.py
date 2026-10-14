"""Fallback backfill ledgers: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.cycle.lenient_sync_run_cycle import normalize_lenient_sync_run_cycle_code
from acme_data.domains.ingestion.sync_run.cycle.sync_run_tier import SyncRunTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackBackfillLedgerStatus(StrEnum):
    """Where a fallback backfill ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackBackfillLedger:
    """A fallback backfill ledger as the backfill team keeps it."""

    code: str
    title: str
    region: str
    reviewer: str
    maximum: float
    status: FallbackBackfillLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackBackfillLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackBackfillLedgerStatus) -> bool:
        match self.status:
            case FallbackBackfillLedgerStatus.REQUESTED:
                return next_ == FallbackBackfillLedgerStatus.GRANTED or next_ == FallbackBackfillLedgerStatus.REVOKED
            case FallbackBackfillLedgerStatus.GRANTED:
                return next_ == FallbackBackfillLedgerStatus.EXPIRED
            case FallbackBackfillLedgerStatus.REVOKED:
                match next_:
                    case FallbackBackfillLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackBackfillLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback backfill ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> FallbackBackfillLedger:
        return FallbackBackfillLedger(
            code=self.code,
            title=self.title,
            region=self.region,
            reviewer=self.reviewer,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_backfill_ledger(code: str, title: str) -> FallbackBackfillLedger:
    """Starts a fallback backfill ledger in status requested."""
    return FallbackBackfillLedger(
        code=code,
        title=title,
        region="",
        reviewer="",
        maximum=0.0,
        status=FallbackBackfillLedgerStatus.REQUESTED,
    )


class FallbackBackfillLedgerRule(Protocol):
    """A rule a fallback backfill ledger must pass. Check returns its problems, or none."""

    def check(self, item: FallbackBackfillLedger) -> list[str]: ...


@dataclass
class FallbackBackfillLedgerRegionLengthRule:
    max_length: int

    def check(self, item: FallbackBackfillLedger) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackBackfillLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackBackfillLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class FallbackBackfillLedgerTitleLengthRule:
    max_length: int

    def check(self, item: FallbackBackfillLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackBackfillLedgerValidator:
    """Runs every rule of a fallback backfill ledger."""

    rules: list[FallbackBackfillLedgerRule]

    def validate(self, item: FallbackBackfillLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackBackfillLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackBackfillLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_backfill_ledger_validator() -> FallbackBackfillLedgerValidator:
    return FallbackBackfillLedgerValidator(
        rules=[FallbackBackfillLedgerRegionLengthRule(max_length=16), FallbackBackfillLedgerAllowedCodeRule(allowed=["primary"]), FallbackBackfillLedgerTitleLengthRule(max_length=255)],
    )


class FallbackBackfillLedgerStore(Protocol):
    """Keeps fallback backfill ledgers by code."""

    def find(self, code: str) -> FallbackBackfillLedger | None: ...

    def save(self, item: FallbackBackfillLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackBackfillLedger]: ...


@dataclass
class MemoryFallbackBackfillLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackBackfillLedger]
    order: list[str]

    def find(self, code: str) -> FallbackBackfillLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackBackfillLedger) -> None:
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

    def list(self) -> list[FallbackBackfillLedger]:
        out: list[FallbackBackfillLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_backfill_ledger_store() -> FallbackBackfillLedgerStore:
    return MemoryFallbackBackfillLedgerStore(items={}, order=[])


@dataclass
class CachedFallbackBackfillLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackBackfillLedgerStore
    entries: dict[str, FallbackBackfillLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackBackfillLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackBackfillLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackBackfillLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackBackfillLedger]:
        return self.inner.list()


def new_cached_fallback_backfill_ledger_store(
    inner: MemoryFallbackBackfillLedgerStore,
    ttl: int,
    clock: Clock,
) -> FallbackBackfillLedgerStore:
    return CachedFallbackBackfillLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackBackfillLedgerQuery:
    """Selects fallback backfill ledgers. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackBackfillLedger) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackBackfillLedger]) -> list[FallbackBackfillLedger]:
        matched: list[FallbackBackfillLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_backfill_ledgers(
    store: FallbackBackfillLedgerStore,
    query: FallbackBackfillLedgerQuery,
) -> list[FallbackBackfillLedger]:
    return query.apply(store.list())


class FallbackBackfillLedgerModifier(Protocol):
    """One step of the fallback backfill ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackBackfillLedger, value: float) -> float: ...


@dataclass
class RoundingFallbackBackfillLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackBackfillLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFallbackBackfillLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackBackfillLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackBackfillLedgerMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: FallbackBackfillLedger, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class RegionFallbackBackfillLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: FallbackBackfillLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackBackfillLedgerEngine:
    """Runs the fallback backfill ledger steps in order and keeps a trace of each."""

    steps: list[FallbackBackfillLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackBackfillLedger) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[FallbackBackfillLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_backfill_ledger_engine() -> FallbackBackfillLedgerEngine:
    return FallbackBackfillLedgerEngine(
        steps=[RoundingFallbackBackfillLedgerAdjuster(step=1.0), MinimumFallbackBackfillLedgerAdjuster(minimum=7.3), FallbackBackfillLedgerMaximumOffsetAdjuster(weight=0.31), RegionFallbackBackfillLedgerAdjuster(factors={"central": 0.93, "retail": 1.04})],
        trace=[],
        floor=3.2,
        ceiling=64865.0,
    )


@dataclass
class FallbackBackfillLedgerView:
    """How screens and exports show a fallback backfill ledger."""

    code: str
    title: str
    region: str
    reviewer: str
    maximum: str
    status_label: str


def to_fallback_backfill_ledger_view(item: FallbackBackfillLedger) -> FallbackBackfillLedgerView:
    return FallbackBackfillLedgerView(
        code=item.code,
        title=truncate(item.title, 120),
        region=item.region,
        reviewer=item.reviewer,
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_backfill_ledger_views(items: list[FallbackBackfillLedger]) -> list[FallbackBackfillLedgerView]:
    views: list[FallbackBackfillLedgerView] = []
    for item in items:
        views.append(to_fallback_backfill_ledger_view(item))
    return views


def sum_fallback_backfill_ledger_view(view: FallbackBackfillLedgerView) -> float:
    parsed_maximum = float(view.maximum)
    return parsed_maximum


@dataclass
class FallbackBackfillLedgerDesk:
    """Moves fallback backfill ledgers through their life cycle and keeps a journal of what it did."""

    store: FallbackBackfillLedgerStore
    validator: FallbackBackfillLedgerValidator
    clock: Clock
    journal: list[str]
    engine: FallbackBackfillLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback backfill ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackBackfillLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback backfill ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackBackfillLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback backfill ledger {code} not found")
        result = self.engine.run(item)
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


def new_fallback_backfill_ledger_desk(
    store: FallbackBackfillLedgerStore,
    clock: Clock,
) -> FallbackBackfillLedgerDesk:
    return FallbackBackfillLedgerDesk(
        store=store,
        validator=default_fallback_backfill_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_backfill_ledger_engine(),
    )


def normalize_fallback_backfill_ledger_code(code: str) -> str:
    """Puts a fallback backfill ledger code in its canonical FBL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FBL-"):
        return clean
    return f"FBL-{clean.replace(' ', '-')}"


def classify_fallback_backfill_ledger(score: float) -> str:
    """Names the band a fallback backfill ledger score falls in."""
    if score < 36.7:
        return "minimal"
    if score < 57.3:
        return "ok"
    if score < 77.5:
        return "high"
    return "watch"


def summarize_sync_run_tiers_for_ledger(items: list[SyncRunTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_fallback_backfill_ledgers_from_tier(items: list[SyncRunTier]) -> list[FallbackBackfillLedger]:
    out: list[FallbackBackfillLedger] = []
    for item in items:
        derived = new_fallback_backfill_ledger(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_fallback_backfill_ledger(item: FallbackBackfillLedger) -> str:
    return normalize_lenient_sync_run_cycle_code(item.code)
