"""Tiered replay records: the record, its validation rules, stores, calculation, reports, and policies."""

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
from acme_data.kit.text import normalize


class TieredReplayRecordStatus(StrEnum):
    """Where a tiered replay record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredReplayRecord:
    """One tiered replay record, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    updated_at: int
    country: str
    maximum: float
    column: str
    external_ref: str
    dataset_id: str
    segment: str
    status: TieredReplayRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredReplayRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredReplayRecordStatus) -> bool:
        match self.status:
            case TieredReplayRecordStatus.NEW:
                match next_:
                    case TieredReplayRecordStatus.QUEUED | TieredReplayRecordStatus.DONE:
                        return True
                return False
            case TieredReplayRecordStatus.QUEUED:
                return next_ == TieredReplayRecordStatus.RUNNING or next_ == TieredReplayRecordStatus.FAILED
            case TieredReplayRecordStatus.RUNNING:
                match next_:
                    case TieredReplayRecordStatus.FAILED:
                        return True
                return False
            case TieredReplayRecordStatus.DONE:
                return next_ == TieredReplayRecordStatus.FAILED
        return False

    def move_to(self, next_: TieredReplayRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered replay record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(float(self.watermark) - float(self.updated_at), 2)

    def copy(self) -> TieredReplayRecord:
        return TieredReplayRecord(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            updated_at=self.updated_at,
            country=self.country,
            maximum=self.maximum,
            column=self.column,
            external_ref=self.external_ref,
            dataset_id=self.dataset_id,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_replay_record(code: str, title: str) -> TieredReplayRecord:
    """Starts a tiered replay record in status new."""
    return TieredReplayRecord(
        code=code,
        title=title,
        watermark=0,
        updated_at=0,
        country="",
        maximum=0.0,
        column="",
        external_ref="",
        dataset_id="",
        segment="",
        status=TieredReplayRecordStatus.NEW,
    )


class TieredReplayRecordRule(Protocol):
    """A rule a tiered replay record must pass. Check returns its problems, or none."""

    def check(self, item: TieredReplayRecord) -> list[str]: ...


@dataclass
class TieredReplayRecordMaximumRangeRule:
    min: float
    max: float

    def check(self, item: TieredReplayRecord) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredReplayRecordCountryLengthRule:
    max_length: int

    def check(self, item: TieredReplayRecord) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredReplayRecordAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: TieredReplayRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is unknown"]
        return []


@dataclass
class TieredReplayRecordCodeLengthRule:
    max_length: int

    def check(self, item: TieredReplayRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredReplayRecordRequiredTitleRule:
    message: str

    def check(self, item: TieredReplayRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredReplayRecordValidator:
    """Runs every rule of a tiered replay record."""

    rules: list[TieredReplayRecordRule]

    def validate(self, item: TieredReplayRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredReplayRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredReplayRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_replay_record_validator() -> TieredReplayRecordValidator:
    return TieredReplayRecordValidator(
        rules=[TieredReplayRecordMaximumRangeRule(min=0.1, max=652.3), TieredReplayRecordCountryLengthRule(max_length=120), TieredReplayRecordAllowedSegmentRule(allowed=["manual"]), TieredReplayRecordCodeLengthRule(max_length=1000), TieredReplayRecordRequiredTitleRule(message="tiered replay record needs this field")],
    )


class TieredReplayRecordStore(Protocol):
    """Keeps tiered replay records by code."""

    def find(self, code: str) -> TieredReplayRecord | None: ...

    def save(self, item: TieredReplayRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredReplayRecord]: ...


@dataclass
class MemoryTieredReplayRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredReplayRecord]
    order: list[str]

    def find(self, code: str) -> TieredReplayRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredReplayRecord) -> None:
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

    def list(self) -> list[TieredReplayRecord]:
        out: list[TieredReplayRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_replay_record_store() -> TieredReplayRecordStore:
    return MemoryTieredReplayRecordStore(items={}, order=[])


@dataclass
class CachedTieredReplayRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredReplayRecordStore
    entries: dict[str, TieredReplayRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredReplayRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredReplayRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredReplayRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredReplayRecord]:
        return self.inner.list()


def new_cached_tiered_replay_record_store(
    inner: MemoryTieredReplayRecordStore,
    ttl: int,
    clock: Clock,
) -> TieredReplayRecordStore:
    return CachedTieredReplayRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredReplayRecordQuery:
    """Selects tiered replay records. Empty fields match all."""

    country: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredReplayRecord) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredReplayRecord]) -> list[TieredReplayRecord]:
        matched: list[TieredReplayRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_replay_records(
    store: TieredReplayRecordStore,
    query: TieredReplayRecordQuery,
) -> list[TieredReplayRecord]:
    return query.apply(store.list())


class TieredReplayRecordStep(Protocol):
    """One step of the tiered replay record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredReplayRecord, value: float) -> float: ...


@dataclass
class FlaggedTieredReplayRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredReplayRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredReplayRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredReplayRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredReplayRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredReplayRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredReplayRecordEngine:
    """Runs the tiered replay record steps in order and keeps a trace of each."""

    steps: list[TieredReplayRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredReplayRecord) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredReplayRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_replay_record_engine(flags: Registry) -> TieredReplayRecordEngine:
    return TieredReplayRecordEngine(
        steps=[FlaggedTieredReplayRecordAdjuster(flags=flags, flag="tiered-replay-record-batched", percent=-1.0), RoundingTieredReplayRecordAdjuster(step=0.1), MinimumTieredReplayRecordAdjuster(minimum=46.3)],
        trace=[],
        floor=2.6,
        ceiling=92012.5,
    )


@dataclass
class TieredReplayRecordReport:
    """Totals of tiered replay records by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_tiered_replay_record_report(
    title: str,
    items: list[TieredReplayRecord],
    clock: Clock,
) -> TieredReplayRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredReplayRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_tiered_replay_record_code(code: str) -> str:
    """Puts a tiered replay record code in its canonical TRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRR-"):
        return clean
    return f"TRR-{clean.replace(' ', '-')}"


def tiered_replay_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26367.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26367.0:
            break
        spent += amount
        accepted += 1
    return accepted
