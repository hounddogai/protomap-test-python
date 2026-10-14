"""Global feature view ledgers: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.cycle.feature_view_cycle import FeatureViewCycle
from acme_data.domains.mlops.feature_view.cycle.weighted_feature_view_score import (
    normalize_weighted_feature_view_score_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalFeatureViewLedgerStatus(StrEnum):
    """Where a global feature view ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalFeatureViewLedger:
    """A global feature view ledger as the feature view team keeps it."""

    code: str
    title: str
    partition: str
    schema_version: int
    label: str
    batch_size: int
    job_id: str
    feature_name: str
    maximum: float
    column: str
    status: GlobalFeatureViewLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalFeatureViewLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalFeatureViewLedgerStatus) -> bool:
        match self.status:
            case GlobalFeatureViewLedgerStatus.REQUESTED:
                return next_ == GlobalFeatureViewLedgerStatus.REVOKED or next_ == GlobalFeatureViewLedgerStatus.EXPIRED
            case GlobalFeatureViewLedgerStatus.GRANTED:
                match next_:
                    case GlobalFeatureViewLedgerStatus.REVOKED | GlobalFeatureViewLedgerStatus.EXPIRED:
                        return True
                return False
            case GlobalFeatureViewLedgerStatus.REVOKED:
                return next_ == GlobalFeatureViewLedgerStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalFeatureViewLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global feature view ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(self.maximum + float(self.schema_version), 2)

    def copy(self) -> GlobalFeatureViewLedger:
        return GlobalFeatureViewLedger(
            code=self.code,
            title=self.title,
            partition=self.partition,
            schema_version=self.schema_version,
            label=self.label,
            batch_size=self.batch_size,
            job_id=self.job_id,
            feature_name=self.feature_name,
            maximum=self.maximum,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_feature_view_ledger(code: str, title: str) -> GlobalFeatureViewLedger:
    """Starts a global feature view ledger in status requested."""
    return GlobalFeatureViewLedger(
        code=code,
        title=title,
        partition="",
        schema_version=0,
        label="",
        batch_size=0,
        job_id="",
        feature_name="",
        maximum=0.0,
        column="",
        status=GlobalFeatureViewLedgerStatus.REQUESTED,
    )


class GlobalFeatureViewLedgerRule(Protocol):
    """A rule a global feature view ledger must pass. Check returns its problems, or none."""

    def check(self, item: GlobalFeatureViewLedger) -> list[str]: ...


@dataclass
class GlobalFeatureViewLedgerLabelLengthRule:
    max_length: int

    def check(self, item: GlobalFeatureViewLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalFeatureViewLedgerAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalFeatureViewLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class GlobalFeatureViewLedgerPartitionLengthRule:
    max_length: int

    def check(self, item: GlobalFeatureViewLedger) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalFeatureViewLedgerValidator:
    """Runs every rule of a global feature view ledger."""

    rules: list[GlobalFeatureViewLedgerRule]

    def validate(self, item: GlobalFeatureViewLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalFeatureViewLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalFeatureViewLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_feature_view_ledger_validator() -> GlobalFeatureViewLedgerValidator:
    return GlobalFeatureViewLedgerValidator(
        rules=[GlobalFeatureViewLedgerLabelLengthRule(max_length=3600), GlobalFeatureViewLedgerAllowedLabelRule(allowed=[]), GlobalFeatureViewLedgerPartitionLengthRule(max_length=64)],
    )


class GlobalFeatureViewLedgerStore(Protocol):
    """Keeps global feature view ledgers by code."""

    def find(self, code: str) -> GlobalFeatureViewLedger | None: ...

    def save(self, item: GlobalFeatureViewLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalFeatureViewLedger]: ...


@dataclass
class MemoryGlobalFeatureViewLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalFeatureViewLedger]
    order: list[str]

    def find(self, code: str) -> GlobalFeatureViewLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalFeatureViewLedger) -> None:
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

    def list(self) -> list[GlobalFeatureViewLedger]:
        out: list[GlobalFeatureViewLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_feature_view_ledger_store() -> GlobalFeatureViewLedgerStore:
    return MemoryGlobalFeatureViewLedgerStore(items={}, order=[])


@dataclass
class CachedGlobalFeatureViewLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalFeatureViewLedgerStore
    entries: dict[str, GlobalFeatureViewLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalFeatureViewLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalFeatureViewLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalFeatureViewLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalFeatureViewLedger]:
        return self.inner.list()


def new_cached_global_feature_view_ledger_store(
    inner: MemoryGlobalFeatureViewLedgerStore,
    ttl: int,
    clock: Clock,
) -> GlobalFeatureViewLedgerStore:
    return CachedGlobalFeatureViewLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalFeatureViewLedgerQuery:
    """Selects global feature view ledgers. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalFeatureViewLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalFeatureViewLedger]) -> list[GlobalFeatureViewLedger]:
        matched: list[GlobalFeatureViewLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_feature_view_ledgers(
    store: GlobalFeatureViewLedgerStore,
    query: GlobalFeatureViewLedgerQuery,
) -> list[GlobalFeatureViewLedger]:
    return query.apply(store.list())


class GlobalFeatureViewLedgerStep(Protocol):
    """One step of the global feature view ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalFeatureViewLedger, value: float) -> float: ...


@dataclass
class TieredGlobalFeatureViewLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalFeatureViewLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedGlobalFeatureViewLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalFeatureViewLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleGlobalFeatureViewLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalFeatureViewLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalFeatureViewLedgerSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: GlobalFeatureViewLedger, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class GlobalFeatureViewLedgerEngine:
    """Runs the global feature view ledger steps in order and keeps a trace of each."""

    steps: list[GlobalFeatureViewLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalFeatureViewLedger) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[GlobalFeatureViewLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_feature_view_ledger_engine(flags: Registry) -> GlobalFeatureViewLedgerEngine:
    return GlobalFeatureViewLedgerEngine(
        steps=[TieredGlobalFeatureViewLedgerAdjuster(bounds=[1538.0, 4960.0, 5000.0, 7104.0], rates=[1.04, 0.96, 1.04, 1.12]), FlaggedGlobalFeatureViewLedgerAdjuster(flags=flags, flag="global-feature-view-ledger-tiered", percent=3.6), TitleGlobalFeatureViewLedgerAdjuster(factors={"north": 0.77, "retail": 1.07}), GlobalFeatureViewLedgerSchemaVersionOffsetAdjuster(weight=0.03)],
        trace=[],
        floor=3.3,
        ceiling=90811.5,
    )


@dataclass
class GlobalFeatureViewLedgerView:
    """How screens and exports show a global feature view ledger."""

    code: str
    title_text: str
    partition: str
    schema_version: str
    label_text: str
    batch_size: str
    job_id: str
    feature_name: str
    maximum: str
    column: str
    status_label: str


def to_global_feature_view_ledger_view(item: GlobalFeatureViewLedger) -> GlobalFeatureViewLedgerView:
    return GlobalFeatureViewLedgerView(
        code=truncate(item.code, 80),
        title_text=item.title,
        partition=item.partition,
        schema_version=str(item.schema_version),
        label_text=item.label,
        batch_size=str(item.batch_size),
        job_id=truncate(item.job_id, 120),
        feature_name=truncate(item.feature_name, 80),
        maximum=format(item.maximum, ".2f"),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_global_feature_view_ledger_views(items: list[GlobalFeatureViewLedger]) -> list[GlobalFeatureViewLedgerView]:
    views: list[GlobalFeatureViewLedgerView] = []
    for item in items:
        views.append(to_global_feature_view_ledger_view(item))
    return views


def sum_global_feature_view_ledger_view(view: GlobalFeatureViewLedgerView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_batch_size = int(view.batch_size)
    parsed_maximum = float(view.maximum)
    return float(parsed_schema_version) + float(parsed_batch_size) + parsed_maximum


@dataclass
class GlobalFeatureViewLedgerReport:
    """Totals of global feature view ledgers by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_global_feature_view_ledger_report(
    title: str,
    items: list[GlobalFeatureViewLedger],
    clock: Clock,
) -> GlobalFeatureViewLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return GlobalFeatureViewLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalFeatureViewLedgerManager:
    """Moves global feature view ledgers through their life cycle and keeps a journal of what it did."""

    store: GlobalFeatureViewLedgerStore
    validator: GlobalFeatureViewLedgerValidator
    clock: Clock
    journal: list[str]
    engine: GlobalFeatureViewLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global feature view ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalFeatureViewLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global feature view ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalFeatureViewLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global feature view ledger {code} not found")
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


def new_global_feature_view_ledger_manager(
    store: GlobalFeatureViewLedgerStore,
    clock: Clock,
    flags: Registry,
) -> GlobalFeatureViewLedgerManager:
    return GlobalFeatureViewLedgerManager(
        store=store,
        validator=default_global_feature_view_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_global_feature_view_ledger_engine(flags),
    )


def global_feature_view_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def global_feature_view_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_global_feature_view_ledger(score: float) -> str:
    """Names the band a global feature view ledger score falls in."""
    if score < 3.0:
        return "watch"
    if score < 30.2:
        return "medium"
    if score < 60.0:
        return "ok"
    if score < 74.2:
        return "minimal"
    return "critical"


def summarize_feature_view_cycles_for_ledger(items: list[FeatureViewCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_global_feature_view_ledgers_from_cycle(items: list[FeatureViewCycle]) -> list[GlobalFeatureViewLedger]:
    out: list[GlobalFeatureViewLedger] = []
    for item in items:
        derived = new_global_feature_view_ledger(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_global_feature_view_ledger(item: GlobalFeatureViewLedger) -> str:
    return normalize_weighted_feature_view_score_code(item.code)
