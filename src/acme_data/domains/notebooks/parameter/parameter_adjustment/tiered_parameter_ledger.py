"""Tiered parameter ledgers: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredParameterLedgerStatus(StrEnum):
    """Where a tiered parameter ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredParameterLedger:
    """One tiered parameter ledger, with what the planners need to act on it."""

    code: str
    name: str
    ratio: float
    retries: int
    sequence: int
    reviewer: str
    priority: int
    created_at: int
    maximum: float
    status: TieredParameterLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredParameterLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredParameterLedgerStatus) -> bool:
        match self.status:
            case TieredParameterLedgerStatus.REQUESTED:
                return next_ == TieredParameterLedgerStatus.EXPIRED
            case TieredParameterLedgerStatus.GRANTED:
                return next_ == TieredParameterLedgerStatus.REVOKED or next_ == TieredParameterLedgerStatus.EXPIRED
            case TieredParameterLedgerStatus.REVOKED:
                match next_:
                    case TieredParameterLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredParameterLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered parameter ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(self.ratio + float(self.created_at), 2)

    def copy(self) -> TieredParameterLedger:
        return TieredParameterLedger(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            retries=self.retries,
            sequence=self.sequence,
            reviewer=self.reviewer,
            priority=self.priority,
            created_at=self.created_at,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_parameter_ledger(code: str, name: str) -> TieredParameterLedger:
    """Starts a tiered parameter ledger in status requested."""
    return TieredParameterLedger(
        code=code,
        name=name,
        ratio=0.0,
        retries=0,
        sequence=0,
        reviewer="",
        priority=0,
        created_at=0,
        maximum=0.0,
        status=TieredParameterLedgerStatus.REQUESTED,
    )


class TieredParameterLedgerRule(Protocol):
    """A rule a tiered parameter ledger must pass. Check returns its problems, or none."""

    def check(self, item: TieredParameterLedger) -> list[str]: ...


@dataclass
class TieredParameterLedgerRequiredNameRule:
    message: str

    def check(self, item: TieredParameterLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredParameterLedgerCodeLengthRule:
    max_length: int

    def check(self, item: TieredParameterLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredParameterLedgerRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredParameterLedger) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class TieredParameterLedgerRetriesRangeRule:
    min: int
    max: int

    def check(self, item: TieredParameterLedger) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class TieredParameterLedgerValidator:
    """Runs every rule of a tiered parameter ledger."""

    rules: list[TieredParameterLedgerRule]

    def validate(self, item: TieredParameterLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredParameterLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredParameterLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_parameter_ledger_validator() -> TieredParameterLedgerValidator:
    return TieredParameterLedgerValidator(
        rules=[TieredParameterLedgerRequiredNameRule(message="tiered parameter ledger needs this field"), TieredParameterLedgerCodeLengthRule(max_length=80), TieredParameterLedgerRatioRangeRule(min=8.5, max=3972.9), TieredParameterLedgerRetriesRangeRule(min=120, max=3600)],
    )


class TieredParameterLedgerStore(Protocol):
    """Keeps tiered parameter ledgers by code."""

    def find(self, code: str) -> TieredParameterLedger | None: ...

    def save(self, item: TieredParameterLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredParameterLedger]: ...


@dataclass
class MemoryTieredParameterLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredParameterLedger]
    order: list[str]

    def find(self, code: str) -> TieredParameterLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredParameterLedger) -> None:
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

    def list(self) -> list[TieredParameterLedger]:
        out: list[TieredParameterLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_parameter_ledger_store() -> TieredParameterLedgerStore:
    return MemoryTieredParameterLedgerStore(items={}, order=[])


@dataclass
class CachedTieredParameterLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredParameterLedgerStore
    entries: dict[str, TieredParameterLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredParameterLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredParameterLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredParameterLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredParameterLedger]:
        return self.inner.list()


def new_cached_tiered_parameter_ledger_store(
    inner: MemoryTieredParameterLedgerStore,
    ttl: int,
    clock: Clock,
) -> TieredParameterLedgerStore:
    return CachedTieredParameterLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredParameterLedgerQuery:
    """Selects tiered parameter ledgers. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredParameterLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredParameterLedger]) -> list[TieredParameterLedger]:
        matched: list[TieredParameterLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_parameter_ledgers(
    store: TieredParameterLedgerStore,
    query: TieredParameterLedgerQuery,
) -> list[TieredParameterLedger]:
    return query.apply(store.list())


class TieredParameterLedgerStep(Protocol):
    """One step of the tiered parameter ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredParameterLedger, value: float) -> float: ...


@dataclass
class TieredParameterLedgerSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: TieredParameterLedger, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class FlaggedTieredParameterLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredParameterLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredParameterLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredParameterLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredParameterLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredParameterLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredParameterLedgerEngine:
    """Runs the tiered parameter ledger steps in order and keeps a trace of each."""

    steps: list[TieredParameterLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredParameterLedger) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredParameterLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_parameter_ledger_engine(flags: Registry) -> TieredParameterLedgerEngine:
    return TieredParameterLedgerEngine(
        steps=[TieredParameterLedgerSequenceOffsetAdjuster(weight=1.38), FlaggedTieredParameterLedgerAdjuster(flags=flags, flag="tiered-parameter-ledger-tiered", percent=0.3), RoundingTieredParameterLedgerAdjuster(step=1.0), PercentTieredParameterLedgerAdjuster(percent=1.8)],
        trace=[],
        floor=1.2,
        ceiling=28689.3,
    )


@dataclass
class TieredParameterLedgerView:
    """How screens and exports show a tiered parameter ledger."""

    code: str
    name: str
    ratio: str
    retries_text: str
    sequence: str
    reviewer: str
    priority: str
    created_at: str
    maximum: str
    status_label: str


def to_tiered_parameter_ledger_view(item: TieredParameterLedger) -> TieredParameterLedgerView:
    return TieredParameterLedgerView(
        code=item.code,
        name=truncate(item.name, 40),
        ratio=format(item.ratio, ".2f"),
        retries_text=str(item.retries),
        sequence=str(item.sequence),
        reviewer=item.reviewer,
        priority=str(item.priority),
        created_at=str(item.created_at),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_parameter_ledger_views(items: list[TieredParameterLedger]) -> list[TieredParameterLedgerView]:
    views: list[TieredParameterLedgerView] = []
    for item in items:
        views.append(to_tiered_parameter_ledger_view(item))
    return views


def sum_tiered_parameter_ledger_view(view: TieredParameterLedgerView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_retries = int(view.retries_text)
    parsed_sequence = int(view.sequence)
    return parsed_ratio + float(parsed_retries) + float(parsed_sequence)


@dataclass
class TieredParameterLedgerReport:
    """Totals of tiered parameter ledgers by name."""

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


def build_tiered_parameter_ledger_report(
    title: str,
    items: list[TieredParameterLedger],
    clock: Clock,
) -> TieredParameterLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredParameterLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_parameter_ledger(score: float) -> str:
    """Names the band a tiered parameter ledger score falls in."""
    if score < 16.4:
        return "high"
    if score < 37.6:
        return "minimal"
    return "medium"


def tiered_parameter_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def tiered_parameter_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
