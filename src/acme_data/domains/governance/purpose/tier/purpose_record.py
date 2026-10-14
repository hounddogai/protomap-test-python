"""Purpose records: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeRecordStatus(StrEnum):
    """Where a purpose record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposeRecord:
    """The record of a purpose record and its current status."""

    code: str
    title: str
    column: str
    null_ratio: float
    floor_value: float
    row_count: int
    currency: str
    name: str
    attempts: int
    status: PurposeRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposeRecordStatus) -> bool:
        match self.status:
            case PurposeRecordStatus.OPEN:
                return next_ == PurposeRecordStatus.ARCHIVED
            case PurposeRecordStatus.IN_REVIEW:
                match next_:
                    case PurposeRecordStatus.RESOLVED:
                        return True
                return False
            case PurposeRecordStatus.RESOLVED:
                return next_ == PurposeRecordStatus.REOPENED or next_ == PurposeRecordStatus.ARCHIVED
            case PurposeRecordStatus.REOPENED:
                return next_ == PurposeRecordStatus.ARCHIVED
        return False

    def move_to(self, next_: PurposeRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'purpose record'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.attempts) - self.null_ratio, 2)

    def copy(self) -> PurposeRecord:
        return PurposeRecord(
            code=self.code,
            title=self.title,
            column=self.column,
            null_ratio=self.null_ratio,
            floor_value=self.floor_value,
            row_count=self.row_count,
            currency=self.currency,
            name=self.name,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_purpose_record(code: str, title: str) -> PurposeRecord:
    """Starts a purpose record in status open."""
    return PurposeRecord(
        code=code,
        title=title,
        column="",
        null_ratio=0.0,
        floor_value=0.0,
        row_count=0,
        currency="",
        name="",
        attempts=0,
        status=PurposeRecordStatus.OPEN,
    )


class PurposeRecordRule(Protocol):
    """A rule a purpose record must pass. Check returns its problems, or none."""

    def check(self, item: PurposeRecord) -> list[str]: ...


@dataclass
class PurposeRecordColumnLengthRule:
    max_length: int

    def check(self, item: PurposeRecord) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeRecordCurrencyLengthRule:
    max_length: int

    def check(self, item: PurposeRecord) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeRecordRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PurposeRecord) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class PurposeRecordRequiredTitleRule:
    message: str

    def check(self, item: PurposeRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeRecordValidator:
    """Runs every rule of a purpose record."""

    rules: list[PurposeRecordRule]

    def validate(self, item: PurposeRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_record_validator() -> PurposeRecordValidator:
    return PurposeRecordValidator(
        rules=[PurposeRecordColumnLengthRule(max_length=80), PurposeRecordCurrencyLengthRule(max_length=80), PurposeRecordRowCountRangeRule(min=120, max=255), PurposeRecordRequiredTitleRule(message="purpose record needs this field")],
    )


class PurposeRecordStore(Protocol):
    """Keeps purpose records by code."""

    def find(self, code: str) -> PurposeRecord | None: ...

    def save(self, item: PurposeRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeRecord]: ...


@dataclass
class MemoryPurposeRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeRecord]
    order: list[str]

    def find(self, code: str) -> PurposeRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeRecord) -> None:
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

    def list(self) -> list[PurposeRecord]:
        out: list[PurposeRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_record_store() -> PurposeRecordStore:
    return MemoryPurposeRecordStore(items={}, order=[])


@dataclass
class CachedPurposeRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeRecordStore
    entries: dict[str, PurposeRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeRecord]:
        return self.inner.list()


def new_cached_purpose_record_store(inner: MemoryPurposeRecordStore, ttl: int, clock: Clock) -> PurposeRecordStore:
    return CachedPurposeRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeRecordQuery:
    """Selects purpose records. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeRecord]) -> list[PurposeRecord]:
        matched: list[PurposeRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_records(store: PurposeRecordStore, query: PurposeRecordQuery) -> list[PurposeRecord]:
    return query.apply(store.list())


class PurposeRecordAdjuster(Protocol):
    """One step of the purpose record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeRecord, value: float) -> float: ...


@dataclass
class FlaggedPurposeRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPurposeRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPurposeRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PurposeRecordEngine:
    """Runs the purpose record steps in order and keeps a trace of each."""

    steps: list[PurposeRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PurposeRecord) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_purpose_record_engine(flags: Registry) -> PurposeRecordEngine:
    return PurposeRecordEngine(
        steps=[FlaggedPurposeRecordAdjuster(flags=flags, flag="purpose-record-batched", percent=-3.6), MinimumPurposeRecordAdjuster(minimum=45.2), CapPurposeRecordAdjuster(cap=33334.0)],
        trace=[],
        floor=0.3,
        ceiling=46348.1,
    )


@dataclass
class PurposeRecordView:
    """How screens and exports show a purpose record."""

    code_text: str
    title_text: str
    column: str
    null_ratio_text: str
    floor_value: str
    row_count: str
    currency: str
    name_text: str
    attempts_text: str
    status_label: str


def to_purpose_record_view(item: PurposeRecord) -> PurposeRecordView:
    return PurposeRecordView(
        code_text=item.code,
        title_text=item.title,
        column=item.column,
        null_ratio_text=format(item.null_ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        row_count=str(item.row_count),
        currency=truncate(item.currency, 80),
        name_text=truncate(item.name, 80),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_record_views(items: list[PurposeRecord]) -> list[PurposeRecordView]:
    views: list[PurposeRecordView] = []
    for item in items:
        views.append(to_purpose_record_view(item))
    return views


def sum_purpose_record_view(view: PurposeRecordView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_floor_value = float(view.floor_value)
    parsed_row_count = int(view.row_count)
    return parsed_null_ratio + parsed_floor_value + float(parsed_row_count)


@dataclass
class PurposeRecordReport:
    """Totals of purpose records by title."""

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


def build_purpose_record_report(title: str, items: list[PurposeRecord], clock: Clock) -> PurposeRecordReport:
    groups: dict[str, list[PurposeRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return PurposeRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PurposeRecordDesk:
    """Moves purpose records through their life cycle and keeps a journal of what it did."""

    store: PurposeRecordStore
    validator: PurposeRecordValidator
    clock: Clock
    journal: list[str]
    engine: PurposeRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose record {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeRecordStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeRecordStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose record {code} not found")
        result = self.engine.compute(item)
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


def new_purpose_record_desk(store: PurposeRecordStore, clock: Clock, flags: Registry) -> PurposeRecordDesk:
    return PurposeRecordDesk(
        store=store,
        validator=default_purpose_record_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_record_engine(flags),
    )


def classify_purpose_record(score: float) -> str:
    """Names the band a purpose record score falls in."""
    if score < 4.8:
        return "watch"
    if score < 40.5:
        return "critical"
    if score < 69.9:
        return "low"
    if score < 89.1:
        return "medium"
    return "elevated"


def purpose_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_purpose_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def purpose_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
