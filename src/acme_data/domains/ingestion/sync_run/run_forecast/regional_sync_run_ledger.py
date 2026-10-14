"""Regional sync run ledgers: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalSyncRunLedgerStatus(StrEnum):
    """Where a regional sync run ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalSyncRunLedger:
    """One regional sync run ledger, with what the planners need to act on it."""

    code: str
    name: str
    visible: bool
    ends_at: int
    approved: bool
    threshold: float
    accuracy: float
    updated_at: int
    status: RegionalSyncRunLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSyncRunLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalSyncRunLedgerStatus) -> bool:
        match self.status:
            case RegionalSyncRunLedgerStatus.NEW:
                return next_ == RegionalSyncRunLedgerStatus.RUNNING or next_ == RegionalSyncRunLedgerStatus.FAILED
            case RegionalSyncRunLedgerStatus.QUEUED:
                return next_ == RegionalSyncRunLedgerStatus.RUNNING
            case RegionalSyncRunLedgerStatus.RUNNING:
                return next_ == RegionalSyncRunLedgerStatus.FAILED
            case RegionalSyncRunLedgerStatus.DONE:
                match next_:
                    case RegionalSyncRunLedgerStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalSyncRunLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional sync run ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(self.accuracy * self.threshold, 2)

    def copy(self) -> RegionalSyncRunLedger:
        return RegionalSyncRunLedger(
            code=self.code,
            name=self.name,
            visible=self.visible,
            ends_at=self.ends_at,
            approved=self.approved,
            threshold=self.threshold,
            accuracy=self.accuracy,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_sync_run_ledger(code: str, name: str) -> RegionalSyncRunLedger:
    """Starts a regional sync run ledger in status new."""
    return RegionalSyncRunLedger(
        code=code,
        name=name,
        visible=False,
        ends_at=0,
        approved=False,
        threshold=0.0,
        accuracy=0.0,
        updated_at=0,
        status=RegionalSyncRunLedgerStatus.NEW,
    )


class RegionalSyncRunLedgerRule(Protocol):
    """A rule a regional sync run ledger must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSyncRunLedger) -> list[str]: ...


@dataclass
class RegionalSyncRunLedgerVisibleGuardRule:
    limit: int

    def check(self, item: RegionalSyncRunLedger) -> list[str]:
        if item.visible and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class RegionalSyncRunLedgerAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RegionalSyncRunLedger) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalSyncRunLedgerRequiredCodeRule:
    message: str

    def check(self, item: RegionalSyncRunLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSyncRunLedgerCodePrefixRule:
    prefix: str

    def check(self, item: RegionalSyncRunLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalSyncRunLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalSyncRunLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class RegionalSyncRunLedgerValidator:
    """Runs every rule of a regional sync run ledger."""

    rules: list[RegionalSyncRunLedgerRule]

    def validate(self, item: RegionalSyncRunLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalSyncRunLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSyncRunLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_sync_run_ledger_validator() -> RegionalSyncRunLedgerValidator:
    return RegionalSyncRunLedgerValidator(
        rules=[RegionalSyncRunLedgerVisibleGuardRule(limit=120), RegionalSyncRunLedgerAccuracyRangeRule(min=4.1, max=4109.7), RegionalSyncRunLedgerRequiredCodeRule(message="regional sync run ledger needs an entry"), RegionalSyncRunLedgerCodePrefixRule(prefix="ACM"), RegionalSyncRunLedgerAllowedCodeRule(allowed=["tiered", "regional"])],
    )


class RegionalSyncRunLedgerStore(Protocol):
    """Keeps regional sync run ledgers by code."""

    def find(self, code: str) -> RegionalSyncRunLedger | None: ...

    def save(self, item: RegionalSyncRunLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSyncRunLedger]: ...


@dataclass
class MemoryRegionalSyncRunLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSyncRunLedger]
    order: list[str]

    def find(self, code: str) -> RegionalSyncRunLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSyncRunLedger) -> None:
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

    def list(self) -> list[RegionalSyncRunLedger]:
        out: list[RegionalSyncRunLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_sync_run_ledger_store() -> RegionalSyncRunLedgerStore:
    return MemoryRegionalSyncRunLedgerStore(items={}, order=[])


@dataclass
class CachedRegionalSyncRunLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSyncRunLedgerStore
    entries: dict[str, RegionalSyncRunLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSyncRunLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSyncRunLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSyncRunLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSyncRunLedger]:
        return self.inner.list()


def new_cached_regional_sync_run_ledger_store(
    inner: MemoryRegionalSyncRunLedgerStore,
    ttl: int,
    clock: Clock,
) -> RegionalSyncRunLedgerStore:
    return CachedRegionalSyncRunLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSyncRunLedgerQuery:
    """Selects regional sync run ledgers. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSyncRunLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSyncRunLedger]) -> list[RegionalSyncRunLedger]:
        matched: list[RegionalSyncRunLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_sync_run_ledgers(
    store: RegionalSyncRunLedgerStore,
    query: RegionalSyncRunLedgerQuery,
) -> list[RegionalSyncRunLedger]:
    return query.apply(store.list())


class RegionalSyncRunLedgerStep(Protocol):
    """One step of the regional sync run ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSyncRunLedger, value: float) -> float: ...


@dataclass
class FlaggedRegionalSyncRunLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalSyncRunLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalSyncRunLedgerAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: RegionalSyncRunLedger, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class NameRegionalSyncRunLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalSyncRunLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRegionalSyncRunLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalSyncRunLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalSyncRunLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalSyncRunLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalSyncRunLedgerEngine:
    """Runs the regional sync run ledger steps in order and keeps a trace of each."""

    steps: list[RegionalSyncRunLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalSyncRunLedger) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalSyncRunLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_sync_run_ledger_engine(flags: Registry) -> RegionalSyncRunLedgerEngine:
    return RegionalSyncRunLedgerEngine(
        steps=[FlaggedRegionalSyncRunLedgerAdjuster(flags=flags, flag="regional-sync-run-ledger-capped", percent=-5.1), RegionalSyncRunLedgerAccuracyOffsetAdjuster(weight=1.44), NameRegionalSyncRunLedgerAdjuster(factors={"central": 0.98, "online": 1.1}), RoundingRegionalSyncRunLedgerAdjuster(step=0.1), PercentRegionalSyncRunLedgerAdjuster(percent=17.5)],
        trace=[],
        floor=2.7,
        ceiling=74827.9,
    )


@dataclass
class RegionalSyncRunLedgerReport:
    """Totals of regional sync run ledgers by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_regional_sync_run_ledger_report(
    title: str,
    items: list[RegionalSyncRunLedger],
    clock: Clock,
) -> RegionalSyncRunLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalSyncRunLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalSyncRunLedgerDesk:
    """Moves regional sync run ledgers through their life cycle and keeps a journal of what it did."""

    store: RegionalSyncRunLedgerStore
    validator: RegionalSyncRunLedgerValidator
    clock: Clock
    journal: list[str]
    engine: RegionalSyncRunLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalSyncRunLedgerStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalSyncRunLedgerStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run ledger {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_regional_sync_run_ledger_desk(
    store: RegionalSyncRunLedgerStore,
    clock: Clock,
    flags: Registry,
) -> RegionalSyncRunLedgerDesk:
    return RegionalSyncRunLedgerDesk(
        store=store,
        validator=default_regional_sync_run_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_sync_run_ledger_engine(flags),
    )


def merge_regional_sync_run_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_regional_sync_run_ledger_code(code: str) -> str:
    """Puts a regional sync run ledger code in its canonical RSRL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSRL-"):
        return clean
    return f"RSRL-{clean.replace(' ', '-')}"
