"""Rolling sync run ledgers: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_draft.pending_connector_threshold import (
    PendingConnectorThreshold,
    classify_pending_connector_threshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RollingSyncRunLedgerStatus(StrEnum):
    """Where a rolling sync run ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingSyncRunLedger:
    """One rolling sync run ledger, with what the planners need to act on it."""

    code: str
    label: str
    row_count: int
    job_id: str
    score: float
    maximum: float
    status: RollingSyncRunLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSyncRunLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingSyncRunLedgerStatus) -> bool:
        match self.status:
            case RollingSyncRunLedgerStatus.DRAFT:
                match next_:
                    case RollingSyncRunLedgerStatus.ACTIVE | RollingSyncRunLedgerStatus.CLOSED:
                        return True
                return False
            case RollingSyncRunLedgerStatus.PENDING:
                match next_:
                    case RollingSyncRunLedgerStatus.SUSPENDED | RollingSyncRunLedgerStatus.CLOSED:
                        return True
                return False
            case RollingSyncRunLedgerStatus.ACTIVE:
                match next_:
                    case RollingSyncRunLedgerStatus.SUSPENDED | RollingSyncRunLedgerStatus.CLOSED:
                        return True
                return False
            case RollingSyncRunLedgerStatus.SUSPENDED:
                return next_ == RollingSyncRunLedgerStatus.CLOSED
        return False

    def move_to(self, next_: RollingSyncRunLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling sync run ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling sync run ledger'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.score + float(self.row_count), 2)

    def copy(self) -> RollingSyncRunLedger:
        return RollingSyncRunLedger(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            job_id=self.job_id,
            score=self.score,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_sync_run_ledger(code: str, label: str) -> RollingSyncRunLedger:
    """Starts a rolling sync run ledger in status draft."""
    return RollingSyncRunLedger(
        code=code,
        label=label,
        row_count=0,
        job_id="",
        score=0.0,
        maximum=0.0,
        status=RollingSyncRunLedgerStatus.DRAFT,
    )


class RollingSyncRunLedgerRule(Protocol):
    """A rule a rolling sync run ledger must pass. Check returns its problems, or none."""

    def check(self, item: RollingSyncRunLedger) -> list[str]: ...


@dataclass
class RollingSyncRunLedgerAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: RollingSyncRunLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is stale"]
        return []


@dataclass
class RollingSyncRunLedgerRequiredLabelRule:
    message: str

    def check(self, item: RollingSyncRunLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSyncRunLedgerCodePrefixRule:
    prefix: str

    def check(self, item: RollingSyncRunLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingSyncRunLedgerValidator:
    """Runs every rule of a rolling sync run ledger."""

    rules: list[RollingSyncRunLedgerRule]

    def validate(self, item: RollingSyncRunLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingSyncRunLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSyncRunLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_sync_run_ledger_validator() -> RollingSyncRunLedgerValidator:
    return RollingSyncRunLedgerValidator(
        rules=[RollingSyncRunLedgerAllowedJobIdRule(allowed=["primary"]), RollingSyncRunLedgerRequiredLabelRule(message="rolling sync run ledger needs an entry"), RollingSyncRunLedgerCodePrefixRule(prefix="X")],
    )


class RollingSyncRunLedgerStore(Protocol):
    """Keeps rolling sync run ledgers by code."""

    def find(self, code: str) -> RollingSyncRunLedger | None: ...

    def save(self, item: RollingSyncRunLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingSyncRunLedger]: ...


@dataclass
class MemoryRollingSyncRunLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingSyncRunLedger]
    order: list[str]

    def find(self, code: str) -> RollingSyncRunLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingSyncRunLedger) -> None:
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

    def list(self) -> list[RollingSyncRunLedger]:
        out: list[RollingSyncRunLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_sync_run_ledger_store() -> RollingSyncRunLedgerStore:
    return MemoryRollingSyncRunLedgerStore(items={}, order=[])


@dataclass
class CachedRollingSyncRunLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingSyncRunLedgerStore
    entries: dict[str, RollingSyncRunLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingSyncRunLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingSyncRunLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingSyncRunLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingSyncRunLedger]:
        return self.inner.list()


def new_cached_rolling_sync_run_ledger_store(
    inner: MemoryRollingSyncRunLedgerStore,
    ttl: int,
    clock: Clock,
) -> RollingSyncRunLedgerStore:
    return CachedRollingSyncRunLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingSyncRunLedgerQuery:
    """Selects rolling sync run ledgers. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingSyncRunLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingSyncRunLedger]) -> list[RollingSyncRunLedger]:
        matched: list[RollingSyncRunLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_sync_run_ledgers(
    store: RollingSyncRunLedgerStore,
    query: RollingSyncRunLedgerQuery,
) -> list[RollingSyncRunLedger]:
    return query.apply(store.list())


class RollingSyncRunLedgerAdjuster(Protocol):
    """One step of the rolling sync run ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingSyncRunLedger, value: float) -> float: ...


@dataclass
class LabelRollingSyncRunLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingSyncRunLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRollingSyncRunLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingSyncRunLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRollingSyncRunLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingSyncRunLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingSyncRunLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingSyncRunLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingSyncRunLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingSyncRunLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingSyncRunLedgerEngine:
    """Runs the rolling sync run ledger steps in order and keeps a trace of each."""

    steps: list[RollingSyncRunLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingSyncRunLedger) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[RollingSyncRunLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_sync_run_ledger_engine(flags: Registry) -> RollingSyncRunLedgerEngine:
    return RollingSyncRunLedgerEngine(
        steps=[LabelRollingSyncRunLedgerAdjuster(factors={"retail": 0.71, "online": 0.94, "west": 0.81}), RoundingRollingSyncRunLedgerAdjuster(step=1.0), FlaggedRollingSyncRunLedgerAdjuster(flags=flags, flag="rolling-sync-run-ledger-weighted", percent=9.2), TieredRollingSyncRunLedgerAdjuster(bounds=[4021.0, 4602.0], rates=[0.9, 1.16]), MinimumRollingSyncRunLedgerAdjuster(minimum=17.1)],
        trace=[],
        floor=4.2,
        ceiling=22240.6,
    )


@dataclass
class RollingSyncRunLedgerView:
    """How screens and exports show a rolling sync run ledger."""

    code: str
    label: str
    row_count: str
    job_id: str
    score: str
    maximum_text: str
    status_label: str


def to_rolling_sync_run_ledger_view(item: RollingSyncRunLedger) -> RollingSyncRunLedgerView:
    return RollingSyncRunLedgerView(
        code=truncate(item.code, 80),
        label=item.label,
        row_count=str(item.row_count),
        job_id=item.job_id,
        score=format(item.score, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_sync_run_ledger_views(items: list[RollingSyncRunLedger]) -> list[RollingSyncRunLedgerView]:
    views: list[RollingSyncRunLedgerView] = []
    for item in items:
        views.append(to_rolling_sync_run_ledger_view(item))
    return views


def sum_rolling_sync_run_ledger_view(view: RollingSyncRunLedgerView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_score = float(view.score)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_row_count) + parsed_score + parsed_maximum


@dataclass
class RollingSyncRunLedgerManager:
    """Moves rolling sync run ledgers through their life cycle and keeps a journal of what it did."""

    store: RollingSyncRunLedgerStore
    validator: RollingSyncRunLedgerValidator
    clock: Clock
    journal: list[str]
    engine: RollingSyncRunLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling sync run ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingSyncRunLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling sync run ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingSyncRunLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling sync run ledger {code} not found")
        result = self.engine.price(item)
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


def new_rolling_sync_run_ledger_manager(
    store: RollingSyncRunLedgerStore,
    clock: Clock,
    flags: Registry,
) -> RollingSyncRunLedgerManager:
    return RollingSyncRunLedgerManager(
        store=store,
        validator=default_rolling_sync_run_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_sync_run_ledger_engine(flags),
    )


def rolling_sync_run_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def rolling_sync_run_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61573.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61573.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_connector_thresholds_for_ledger(items: list[PendingConnectorThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_rolling_sync_run_ledgers_from_threshold(
    items: list[PendingConnectorThreshold],
) -> list[RollingSyncRunLedger]:
    out: list[RollingSyncRunLedger] = []
    for item in items:
        derived = new_rolling_sync_run_ledger(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_rolling_sync_run_ledger(item: RollingSyncRunLedger) -> str:
    return classify_pending_connector_threshold(item.weighted_load())
