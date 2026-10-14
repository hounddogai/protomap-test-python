"""Connector ledgers: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorLedgerStatus(StrEnum):
    """Where a connector ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConnectorLedger:
    """The record of a connector ledger and its current status."""

    code: str
    title: str
    freshness_hours: int
    threshold: float
    grace_days: int
    status: ConnectorLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConnectorLedgerStatus) -> bool:
        match self.status:
            case ConnectorLedgerStatus.IDLE:
                return next_ == ConnectorLedgerStatus.DRAINING or next_ == ConnectorLedgerStatus.STOPPED
            case ConnectorLedgerStatus.WARMING:
                match next_:
                    case ConnectorLedgerStatus.STOPPED:
                        return True
                return False
            case ConnectorLedgerStatus.READY:
                return next_ == ConnectorLedgerStatus.DRAINING or next_ == ConnectorLedgerStatus.STOPPED
            case ConnectorLedgerStatus.DRAINING:
                match next_:
                    case ConnectorLedgerStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.grace_days) * float(self.freshness_hours), 2)

    def copy(self) -> ConnectorLedger:
        return ConnectorLedger(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            threshold=self.threshold,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_connector_ledger(code: str, title: str) -> ConnectorLedger:
    """Starts a connector ledger in status idle."""
    return ConnectorLedger(
        code=code,
        title=title,
        freshness_hours=0,
        threshold=0.0,
        grace_days=0,
        status=ConnectorLedgerStatus.IDLE,
    )


class ConnectorLedgerRule(Protocol):
    """A rule a connector ledger must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorLedger) -> list[str]: ...


@dataclass
class ConnectorLedgerFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorLedger) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorLedgerTitleLengthRule:
    max_length: int

    def check(self, item: ConnectorLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorLedgerRequiredCodeRule:
    message: str

    def check(self, item: ConnectorLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorLedgerCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorLedgerThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorLedger) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ConnectorLedgerCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorLedgerValidator:
    """Runs every rule of a connector ledger."""

    rules: list[ConnectorLedgerRule]

    def validate(self, item: ConnectorLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_ledger_validator() -> ConnectorLedgerValidator:
    return ConnectorLedgerValidator(
        rules=[ConnectorLedgerFreshnessHoursRangeRule(min=16, max=255), ConnectorLedgerTitleLengthRule(max_length=255), ConnectorLedgerRequiredCodeRule(message="connector ledger needs this field"), ConnectorLedgerCodeLengthRule(max_length=120), ConnectorLedgerThresholdRangeRule(min=6.3, max=1410.9), ConnectorLedgerCodePrefixRule(prefix="ACM")],
    )


class ConnectorLedgerStore(Protocol):
    """Keeps connector ledgers by code."""

    def find(self, code: str) -> ConnectorLedger | None: ...

    def save(self, item: ConnectorLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorLedger]: ...


@dataclass
class MemoryConnectorLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorLedger]
    order: list[str]

    def find(self, code: str) -> ConnectorLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorLedger) -> None:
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

    def list(self) -> list[ConnectorLedger]:
        out: list[ConnectorLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_ledger_store() -> ConnectorLedgerStore:
    return MemoryConnectorLedgerStore(items={}, order=[])


@dataclass
class CachedConnectorLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorLedgerStore
    entries: dict[str, ConnectorLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorLedger]:
        return self.inner.list()


def new_cached_connector_ledger_store(
    inner: MemoryConnectorLedgerStore,
    ttl: int,
    clock: Clock,
) -> ConnectorLedgerStore:
    return CachedConnectorLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorLedgerQuery:
    """Selects connector ledgers. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorLedger]) -> list[ConnectorLedger]:
        matched: list[ConnectorLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_ledgers(store: ConnectorLedgerStore, query: ConnectorLedgerQuery) -> list[ConnectorLedger]:
    return query.apply(store.list())


class ConnectorLedgerStep(Protocol):
    """One step of the connector ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorLedger, value: float) -> float: ...


@dataclass
class TitleConnectorLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ConnectorLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConnectorLedgerGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: ConnectorLedger, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class FlaggedConnectorLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConnectorLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingConnectorLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapConnectorLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConnectorLedgerEngine:
    """Runs the connector ledger steps in order and keeps a trace of each."""

    steps: list[ConnectorLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConnectorLedger) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_connector_ledger_engine(flags: Registry) -> ConnectorLedgerEngine:
    return ConnectorLedgerEngine(
        steps=[TitleConnectorLedgerAdjuster(factors={"south": 0.97, "north": 0.82}), ConnectorLedgerGraceDaysOffsetAdjuster(weight=0.23), FlaggedConnectorLedgerAdjuster(flags=flags, flag="connector-ledger-primary", percent=-7.2), MinimumConnectorLedgerAdjuster(minimum=2.1), RoundingConnectorLedgerAdjuster(step=0.25), CapConnectorLedgerAdjuster(cap=28831.0)],
        trace=[],
        floor=0.3,
        ceiling=39164.3,
    )


@dataclass
class ConnectorLedgerReport:
    """Totals of connector ledgers by title."""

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


def build_connector_ledger_report(title: str, items: list[ConnectorLedger], clock: Clock) -> ConnectorLedgerReport:
    groups: dict[str, list[ConnectorLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ConnectorLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConnectorLedgerWorkflow:
    """Moves connector ledgers through their life cycle and keeps a journal of what it did."""

    store: ConnectorLedgerStore
    validator: ConnectorLedgerValidator
    clock: Clock
    journal: list[str]
    engine: ConnectorLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorLedgerStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorLedgerStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector ledger {code} not found")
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


def new_connector_ledger_workflow(
    store: ConnectorLedgerStore,
    clock: Clock,
    flags: Registry,
) -> ConnectorLedgerWorkflow:
    return ConnectorLedgerWorkflow(
        store=store,
        validator=default_connector_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_connector_ledger_engine(flags),
    )


def connector_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_connector_ledger(score: float) -> str:
    """Names the band a connector ledger score falls in."""
    if score < 56.3:
        return "ok"
    if score < 72.3:
        return "critical"
    if score < 77.9:
        return "high"
    return "low"


def connector_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79036.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79036.0:
            break
        spent += amount
        accepted += 1
    return accepted
