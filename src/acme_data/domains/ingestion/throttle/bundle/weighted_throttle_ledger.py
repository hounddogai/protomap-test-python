"""Weighted throttle ledgers: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedThrottleLedgerStatus(StrEnum):
    """Where a weighted throttle ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedThrottleLedger:
    """A weighted throttle ledger. Its code is unique within a tenant."""

    code: str
    title: str
    limit: int
    margin: float
    null_ratio: float
    capacity: int
    tags: list[str]
    job_id: str
    summary: str
    drift: float
    status: WeightedThrottleLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedThrottleLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedThrottleLedgerStatus) -> bool:
        match self.status:
            case WeightedThrottleLedgerStatus.IDLE:
                match next_:
                    case WeightedThrottleLedgerStatus.READY | WeightedThrottleLedgerStatus.STOPPED:
                        return True
                return False
            case WeightedThrottleLedgerStatus.WARMING:
                match next_:
                    case WeightedThrottleLedgerStatus.DRAINING:
                        return True
                return False
            case WeightedThrottleLedgerStatus.READY:
                return next_ == WeightedThrottleLedgerStatus.STOPPED
            case WeightedThrottleLedgerStatus.DRAINING:
                return next_ == WeightedThrottleLedgerStatus.STOPPED
        return False

    def move_to(self, next_: WeightedThrottleLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted throttle ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.capacity) - self.margin, 2)

    def copy(self) -> WeightedThrottleLedger:
        return WeightedThrottleLedger(
            code=self.code,
            title=self.title,
            limit=self.limit,
            margin=self.margin,
            null_ratio=self.null_ratio,
            capacity=self.capacity,
            tags=self.tags,
            job_id=self.job_id,
            summary=self.summary,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_throttle_ledger(code: str, title: str) -> WeightedThrottleLedger:
    """Starts a weighted throttle ledger in status idle."""
    return WeightedThrottleLedger(
        code=code,
        title=title,
        limit=0,
        margin=0.0,
        null_ratio=0.0,
        capacity=0,
        tags=[],
        job_id="",
        summary="",
        drift=0.0,
        status=WeightedThrottleLedgerStatus.IDLE,
    )


class WeightedThrottleLedgerRule(Protocol):
    """A rule a weighted throttle ledger must pass. Check returns its problems, or none."""

    def check(self, item: WeightedThrottleLedger) -> list[str]: ...


@dataclass
class WeightedThrottleLedgerSummaryLengthRule:
    max_length: int

    def check(self, item: WeightedThrottleLedger) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedThrottleLedgerMarginRangeRule:
    min: float
    max: float

    def check(self, item: WeightedThrottleLedger) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedThrottleLedgerLimitRangeRule:
    min: int
    max: int

    def check(self, item: WeightedThrottleLedger) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedThrottleLedgerJobIdLengthRule:
    max_length: int

    def check(self, item: WeightedThrottleLedger) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedThrottleLedgerRequiredJobIdRule:
    message: str

    def check(self, item: WeightedThrottleLedger) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedThrottleLedgerRequiredCodeRule:
    message: str

    def check(self, item: WeightedThrottleLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedThrottleLedgerValidator:
    """Runs every rule of a weighted throttle ledger."""

    rules: list[WeightedThrottleLedgerRule]

    def validate(self, item: WeightedThrottleLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedThrottleLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedThrottleLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_throttle_ledger_validator() -> WeightedThrottleLedgerValidator:
    return WeightedThrottleLedgerValidator(
        rules=[WeightedThrottleLedgerSummaryLengthRule(max_length=120), WeightedThrottleLedgerMarginRangeRule(min=8.0, max=3601.6), WeightedThrottleLedgerLimitRangeRule(min=16, max=255), WeightedThrottleLedgerJobIdLengthRule(max_length=80), WeightedThrottleLedgerRequiredJobIdRule(message="weighted throttle ledger needs this field"), WeightedThrottleLedgerRequiredCodeRule(message="weighted throttle ledger needs this field")],
    )


class WeightedThrottleLedgerStore(Protocol):
    """Keeps weighted throttle ledgers by code."""

    def find(self, code: str) -> WeightedThrottleLedger | None: ...

    def save(self, item: WeightedThrottleLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedThrottleLedger]: ...


@dataclass
class MemoryWeightedThrottleLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedThrottleLedger]
    order: list[str]

    def find(self, code: str) -> WeightedThrottleLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedThrottleLedger) -> None:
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

    def list(self) -> list[WeightedThrottleLedger]:
        out: list[WeightedThrottleLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_throttle_ledger_store() -> WeightedThrottleLedgerStore:
    return MemoryWeightedThrottleLedgerStore(items={}, order=[])


@dataclass
class CachedWeightedThrottleLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedThrottleLedgerStore
    entries: dict[str, WeightedThrottleLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedThrottleLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedThrottleLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedThrottleLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedThrottleLedger]:
        return self.inner.list()


def new_cached_weighted_throttle_ledger_store(
    inner: MemoryWeightedThrottleLedgerStore,
    ttl: int,
    clock: Clock,
) -> WeightedThrottleLedgerStore:
    return CachedWeightedThrottleLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedThrottleLedgerQuery:
    """Selects weighted throttle ledgers. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedThrottleLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedThrottleLedger]) -> list[WeightedThrottleLedger]:
        matched: list[WeightedThrottleLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_throttle_ledgers(
    store: WeightedThrottleLedgerStore,
    query: WeightedThrottleLedgerQuery,
) -> list[WeightedThrottleLedger]:
    return query.apply(store.list())


class WeightedThrottleLedgerFactor(Protocol):
    """One step of the weighted throttle ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedThrottleLedger, value: float) -> float: ...


@dataclass
class TieredWeightedThrottleLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedThrottleLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumWeightedThrottleLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedThrottleLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedWeightedThrottleLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedThrottleLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWeightedThrottleLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedThrottleLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedThrottleLedgerNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: WeightedThrottleLedger, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class WeightedThrottleLedgerEngine:
    """Runs the weighted throttle ledger steps in order and keeps a trace of each."""

    steps: list[WeightedThrottleLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedThrottleLedger) -> float:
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

    def evaluate_all(self, items: list[WeightedThrottleLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_throttle_ledger_engine(flags: Registry) -> WeightedThrottleLedgerEngine:
    return WeightedThrottleLedgerEngine(
        steps=[TieredWeightedThrottleLedgerAdjuster(bounds=[170.0, 2689.0, 9443.0], rates=[1.2, 0.89, 0.97]), MinimumWeightedThrottleLedgerAdjuster(minimum=48.9), FlaggedWeightedThrottleLedgerAdjuster(flags=flags, flag="weighted-throttle-ledger-weighted", percent=6.5), PercentWeightedThrottleLedgerAdjuster(percent=-15.6), WeightedThrottleLedgerNullRatioOffsetAdjuster(weight=0.87)],
        trace=[],
        floor=0.4,
        ceiling=74915.2,
    )


@dataclass
class WeightedThrottleLedgerView:
    """How screens and exports show a weighted throttle ledger."""

    code: str
    title: str
    limit: str
    margin: str
    null_ratio: str
    capacity: str
    job_id: str
    summary_text: str
    drift_text: str
    status_label: str


def to_weighted_throttle_ledger_view(item: WeightedThrottleLedger) -> WeightedThrottleLedgerView:
    return WeightedThrottleLedgerView(
        code=item.code,
        title=truncate(item.title, 40),
        limit=str(item.limit),
        margin=format(item.margin, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        capacity=str(item.capacity),
        job_id=item.job_id,
        summary_text=item.summary,
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_throttle_ledger_views(items: list[WeightedThrottleLedger]) -> list[WeightedThrottleLedgerView]:
    views: list[WeightedThrottleLedgerView] = []
    for item in items:
        views.append(to_weighted_throttle_ledger_view(item))
    return views


def sum_weighted_throttle_ledger_view(view: WeightedThrottleLedgerView) -> float:
    parsed_limit = int(view.limit)
    parsed_margin = float(view.margin)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_limit) + parsed_margin + parsed_null_ratio


@dataclass
class WeightedThrottleLedgerReport:
    """Totals of weighted throttle ledgers by title."""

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


def build_weighted_throttle_ledger_report(
    title: str,
    items: list[WeightedThrottleLedger],
    clock: Clock,
) -> WeightedThrottleLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedThrottleLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedThrottleLedgerDesk:
    """Moves weighted throttle ledgers through their life cycle and keeps a journal of what it did."""

    store: WeightedThrottleLedgerStore
    validator: WeightedThrottleLedgerValidator
    clock: Clock
    journal: list[str]
    engine: WeightedThrottleLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted throttle ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedThrottleLedgerStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted throttle ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedThrottleLedgerStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted throttle ledger {code} not found")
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


def new_weighted_throttle_ledger_desk(
    store: WeightedThrottleLedgerStore,
    clock: Clock,
    flags: Registry,
) -> WeightedThrottleLedgerDesk:
    return WeightedThrottleLedgerDesk(
        store=store,
        validator=default_weighted_throttle_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_throttle_ledger_engine(flags),
    )


def weighted_throttle_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def weighted_throttle_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94026.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94026.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_throttle_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
