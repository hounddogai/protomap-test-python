"""Adaptive snapshot records: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveSnapshotRecordStatus(StrEnum):
    """Where a adaptive snapshot record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveSnapshotRecord:
    """A adaptive snapshot record as the snapshot team keeps it."""

    code: str
    name: str
    maximum: float
    quantity: int
    checksum: str
    timezone: str
    channel: str
    column: str
    duration_minutes: int
    grace_days: int
    owner_team: str
    status: AdaptiveSnapshotRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSnapshotRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSnapshotRecordStatus) -> bool:
        match self.status:
            case AdaptiveSnapshotRecordStatus.OPEN:
                match next_:
                    case AdaptiveSnapshotRecordStatus.RESOLVED | AdaptiveSnapshotRecordStatus.REOPENED:
                        return True
                return False
            case AdaptiveSnapshotRecordStatus.IN_REVIEW:
                return next_ == AdaptiveSnapshotRecordStatus.RESOLVED or next_ == AdaptiveSnapshotRecordStatus.REOPENED
            case AdaptiveSnapshotRecordStatus.RESOLVED:
                match next_:
                    case AdaptiveSnapshotRecordStatus.REOPENED | AdaptiveSnapshotRecordStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveSnapshotRecordStatus.REOPENED:
                match next_:
                    case AdaptiveSnapshotRecordStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveSnapshotRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive snapshot record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive snapshot record'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.duration_minutes) - float(self.grace_days), 2)

    def copy(self) -> AdaptiveSnapshotRecord:
        return AdaptiveSnapshotRecord(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            quantity=self.quantity,
            checksum=self.checksum,
            timezone=self.timezone,
            channel=self.channel,
            column=self.column,
            duration_minutes=self.duration_minutes,
            grace_days=self.grace_days,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_snapshot_record(code: str, name: str) -> AdaptiveSnapshotRecord:
    """Starts a adaptive snapshot record in status open."""
    return AdaptiveSnapshotRecord(
        code=code,
        name=name,
        maximum=0.0,
        quantity=0,
        checksum="",
        timezone="",
        channel="",
        column="",
        duration_minutes=0,
        grace_days=0,
        owner_team="",
        status=AdaptiveSnapshotRecordStatus.OPEN,
    )


class AdaptiveSnapshotRecordRule(Protocol):
    """A rule a adaptive snapshot record must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSnapshotRecord) -> list[str]: ...


@dataclass
class AdaptiveSnapshotRecordMaximumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveSnapshotRecord) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveSnapshotRecordChecksumLengthRule:
    max_length: int

    def check(self, item: AdaptiveSnapshotRecord) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSnapshotRecordRequiredChecksumRule:
    message: str

    def check(self, item: AdaptiveSnapshotRecord) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSnapshotRecordQuantityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveSnapshotRecord) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveSnapshotRecordNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveSnapshotRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSnapshotRecordValidator:
    """Runs every rule of a adaptive snapshot record."""

    rules: list[AdaptiveSnapshotRecordRule]

    def validate(self, item: AdaptiveSnapshotRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveSnapshotRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSnapshotRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_snapshot_record_validator() -> AdaptiveSnapshotRecordValidator:
    return AdaptiveSnapshotRecordValidator(
        rules=[AdaptiveSnapshotRecordMaximumRangeRule(min=8.4, max=3356.4), AdaptiveSnapshotRecordChecksumLengthRule(max_length=32), AdaptiveSnapshotRecordRequiredChecksumRule(message="adaptive snapshot record needs a value"), AdaptiveSnapshotRecordQuantityRangeRule(min=120, max=3600), AdaptiveSnapshotRecordNameLengthRule(max_length=16)],
    )


class AdaptiveSnapshotRecordStore(Protocol):
    """Keeps adaptive snapshot records by code."""

    def find(self, code: str) -> AdaptiveSnapshotRecord | None: ...

    def save(self, item: AdaptiveSnapshotRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveSnapshotRecord]: ...


@dataclass
class MemoryAdaptiveSnapshotRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveSnapshotRecord]
    order: list[str]

    def find(self, code: str) -> AdaptiveSnapshotRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveSnapshotRecord) -> None:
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

    def list(self) -> list[AdaptiveSnapshotRecord]:
        out: list[AdaptiveSnapshotRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_snapshot_record_store() -> AdaptiveSnapshotRecordStore:
    return MemoryAdaptiveSnapshotRecordStore(items={}, order=[])


@dataclass
class CachedAdaptiveSnapshotRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveSnapshotRecordStore
    entries: dict[str, AdaptiveSnapshotRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveSnapshotRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveSnapshotRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveSnapshotRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveSnapshotRecord]:
        return self.inner.list()


def new_cached_adaptive_snapshot_record_store(
    inner: MemoryAdaptiveSnapshotRecordStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveSnapshotRecordStore:
    return CachedAdaptiveSnapshotRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveSnapshotRecordQuery:
    """Selects adaptive snapshot records. Empty fields match all."""

    channel: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveSnapshotRecord) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveSnapshotRecord]) -> list[AdaptiveSnapshotRecord]:
        matched: list[AdaptiveSnapshotRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_snapshot_records(
    store: AdaptiveSnapshotRecordStore,
    query: AdaptiveSnapshotRecordQuery,
) -> list[AdaptiveSnapshotRecord]:
    return query.apply(store.list())


class AdaptiveSnapshotRecordFactor(Protocol):
    """One step of the adaptive snapshot record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveSnapshotRecord, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveSnapshotRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveSnapshotRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveSnapshotRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveSnapshotRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveSnapshotRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveSnapshotRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveSnapshotRecordEngine:
    """Runs the adaptive snapshot record steps in order and keeps a trace of each."""

    steps: list[AdaptiveSnapshotRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveSnapshotRecord) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[AdaptiveSnapshotRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_snapshot_record_engine(flags: Registry) -> AdaptiveSnapshotRecordEngine:
    return AdaptiveSnapshotRecordEngine(
        steps=[FlaggedAdaptiveSnapshotRecordAdjuster(flags=flags, flag="adaptive-snapshot-record-adaptive", percent=0.3), MinimumAdaptiveSnapshotRecordAdjuster(minimum=40.8), RoundingAdaptiveSnapshotRecordAdjuster(step=0.1)],
        trace=[],
        floor=0.4,
        ceiling=68379.1,
    )


@dataclass
class AdaptiveSnapshotRecordView:
    """How screens and exports show a adaptive snapshot record."""

    code: str
    name_text: str
    maximum: str
    quantity: str
    checksum_text: str
    timezone_text: str
    channel: str
    column: str
    duration_minutes_text: str
    grace_days: str
    owner_team_text: str
    status_label: str


def to_adaptive_snapshot_record_view(item: AdaptiveSnapshotRecord) -> AdaptiveSnapshotRecordView:
    return AdaptiveSnapshotRecordView(
        code=item.code,
        name_text=item.name,
        maximum=format(item.maximum, ".2f"),
        quantity=str(item.quantity),
        checksum_text=item.checksum,
        timezone_text=item.timezone,
        channel=item.channel,
        column=item.column,
        duration_minutes_text=str(item.duration_minutes),
        grace_days=str(item.grace_days),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_snapshot_record_views(items: list[AdaptiveSnapshotRecord]) -> list[AdaptiveSnapshotRecordView]:
    views: list[AdaptiveSnapshotRecordView] = []
    for item in items:
        views.append(to_adaptive_snapshot_record_view(item))
    return views


def sum_adaptive_snapshot_record_view(view: AdaptiveSnapshotRecordView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_quantity = int(view.quantity)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return parsed_maximum + float(parsed_quantity) + float(parsed_duration_minutes)


@dataclass
class AdaptiveSnapshotRecordReport:
    """Totals of adaptive snapshot records by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_adaptive_snapshot_record_report(
    title: str,
    items: list[AdaptiveSnapshotRecord],
    clock: Clock,
) -> AdaptiveSnapshotRecordReport:
    groups: dict[str, list[AdaptiveSnapshotRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveSnapshotRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return AdaptiveSnapshotRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveSnapshotRecordService:
    """Moves adaptive snapshot records through their life cycle and keeps a journal of what it did."""

    store: AdaptiveSnapshotRecordStore
    validator: AdaptiveSnapshotRecordValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveSnapshotRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive snapshot record {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveSnapshotRecordStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive snapshot record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveSnapshotRecordStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive snapshot record {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_adaptive_snapshot_record_service(
    store: AdaptiveSnapshotRecordStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveSnapshotRecordService:
    return AdaptiveSnapshotRecordService(
        store=store,
        validator=default_adaptive_snapshot_record_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_snapshot_record_engine(flags),
    )


def adaptive_snapshot_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_snapshot_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_adaptive_snapshot_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_adaptive_snapshot_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-snapshot-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
