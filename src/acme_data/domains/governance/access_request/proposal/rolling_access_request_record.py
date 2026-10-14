"""Rolling access request records: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RollingAccessRequestRecordStatus(StrEnum):
    """Where a rolling access request record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingAccessRequestRecord:
    """The record of a rolling access request record and its current status."""

    code: str
    label: str
    sample_rate: float
    partition: str
    name: str
    status: RollingAccessRequestRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAccessRequestRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingAccessRequestRecordStatus) -> bool:
        match self.status:
            case RollingAccessRequestRecordStatus.NEW:
                match next_:
                    case RollingAccessRequestRecordStatus.FAILED:
                        return True
                return False
            case RollingAccessRequestRecordStatus.QUEUED:
                return next_ == RollingAccessRequestRecordStatus.DONE or next_ == RollingAccessRequestRecordStatus.FAILED
            case RollingAccessRequestRecordStatus.RUNNING:
                match next_:
                    case RollingAccessRequestRecordStatus.FAILED:
                        return True
                return False
            case RollingAccessRequestRecordStatus.DONE:
                match next_:
                    case RollingAccessRequestRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingAccessRequestRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling access request record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling access request record'} {self.code}"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> RollingAccessRequestRecord:
        return RollingAccessRequestRecord(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            partition=self.partition,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_access_request_record(code: str, label: str) -> RollingAccessRequestRecord:
    """Starts a rolling access request record in status new."""
    return RollingAccessRequestRecord(
        code=code,
        label=label,
        sample_rate=0.0,
        partition="",
        name="",
        status=RollingAccessRequestRecordStatus.NEW,
    )


class RollingAccessRequestRecordRule(Protocol):
    """A rule a rolling access request record must pass. Check returns its problems, or none."""

    def check(self, item: RollingAccessRequestRecord) -> list[str]: ...


@dataclass
class RollingAccessRequestRecordPartitionLengthRule:
    max_length: int

    def check(self, item: RollingAccessRequestRecord) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAccessRequestRecordCodeLengthRule:
    max_length: int

    def check(self, item: RollingAccessRequestRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAccessRequestRecordRequiredCodeRule:
    message: str

    def check(self, item: RollingAccessRequestRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAccessRequestRecordRequiredNameRule:
    message: str

    def check(self, item: RollingAccessRequestRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAccessRequestRecordCodePrefixRule:
    prefix: str

    def check(self, item: RollingAccessRequestRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingAccessRequestRecordAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RollingAccessRequestRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class RollingAccessRequestRecordValidator:
    """Runs every rule of a rolling access request record."""

    rules: list[RollingAccessRequestRecordRule]

    def validate(self, item: RollingAccessRequestRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingAccessRequestRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAccessRequestRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_access_request_record_validator() -> RollingAccessRequestRecordValidator:
    return RollingAccessRequestRecordValidator(
        rules=[RollingAccessRequestRecordPartitionLengthRule(max_length=3600), RollingAccessRequestRecordCodeLengthRule(max_length=80), RollingAccessRequestRecordRequiredCodeRule(message="rolling access request record needs an entry"), RollingAccessRequestRecordRequiredNameRule(message="rolling access request record needs a value"), RollingAccessRequestRecordCodePrefixRule(prefix="OPS"), RollingAccessRequestRecordAllowedLabelRule(allowed=["adaptive"])],
    )


class RollingAccessRequestRecordStore(Protocol):
    """Keeps rolling access request records by code."""

    def find(self, code: str) -> RollingAccessRequestRecord | None: ...

    def save(self, item: RollingAccessRequestRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAccessRequestRecord]: ...


@dataclass
class MemoryRollingAccessRequestRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAccessRequestRecord]
    order: list[str]

    def find(self, code: str) -> RollingAccessRequestRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAccessRequestRecord) -> None:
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

    def list(self) -> list[RollingAccessRequestRecord]:
        out: list[RollingAccessRequestRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_access_request_record_store() -> RollingAccessRequestRecordStore:
    return MemoryRollingAccessRequestRecordStore(items={}, order=[])


@dataclass
class CachedRollingAccessRequestRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAccessRequestRecordStore
    entries: dict[str, RollingAccessRequestRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAccessRequestRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAccessRequestRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAccessRequestRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAccessRequestRecord]:
        return self.inner.list()


def new_cached_rolling_access_request_record_store(
    inner: MemoryRollingAccessRequestRecordStore,
    ttl: int,
    clock: Clock,
) -> RollingAccessRequestRecordStore:
    return CachedRollingAccessRequestRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAccessRequestRecordQuery:
    """Selects rolling access request records. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAccessRequestRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAccessRequestRecord]) -> list[RollingAccessRequestRecord]:
        matched: list[RollingAccessRequestRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_access_request_records(
    store: RollingAccessRequestRecordStore,
    query: RollingAccessRequestRecordQuery,
) -> list[RollingAccessRequestRecord]:
    return query.apply(store.list())


class RollingAccessRequestRecordAdjuster(Protocol):
    """One step of the rolling access request record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingAccessRequestRecord, value: float) -> float: ...


@dataclass
class TieredRollingAccessRequestRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingAccessRequestRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRollingAccessRequestRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingAccessRequestRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollingAccessRequestRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingAccessRequestRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelRollingAccessRequestRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingAccessRequestRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingAccessRequestRecordEngine:
    """Runs the rolling access request record steps in order and keeps a trace of each."""

    steps: list[RollingAccessRequestRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingAccessRequestRecord) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingAccessRequestRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_access_request_record_engine() -> RollingAccessRequestRecordEngine:
    return RollingAccessRequestRecordEngine(
        steps=[TieredRollingAccessRequestRecordAdjuster(bounds=[491.0, 2419.0, 5252.0, 9269.0], rates=[1.19, 1.1, 0.87, 1.04]), RoundingRollingAccessRequestRecordAdjuster(step=0.1), CapRollingAccessRequestRecordAdjuster(cap=22121.0), LabelRollingAccessRequestRecordAdjuster(factors={"east": 0.81})],
        trace=[],
        floor=0.4,
        ceiling=67049.9,
    )


@dataclass
class RollingAccessRequestRecordView:
    """How screens and exports show a rolling access request record."""

    code_text: str
    label_text: str
    sample_rate: str
    partition_text: str
    name: str
    status_label: str


def to_rolling_access_request_record_view(item: RollingAccessRequestRecord) -> RollingAccessRequestRecordView:
    return RollingAccessRequestRecordView(
        code_text=truncate(item.code, 80),
        label_text=item.label,
        sample_rate=format(item.sample_rate, ".2f"),
        partition_text=item.partition,
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_access_request_record_views(
    items: list[RollingAccessRequestRecord],
) -> list[RollingAccessRequestRecordView]:
    views: list[RollingAccessRequestRecordView] = []
    for item in items:
        views.append(to_rolling_access_request_record_view(item))
    return views


def sum_rolling_access_request_record_view(view: RollingAccessRequestRecordView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    return parsed_sample_rate


def rolling_access_request_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16571.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16571.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_access_request_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_rolling_access_request_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_rolling_access_request_record(score: float) -> str:
    """Names the band a rolling access request record score falls in."""
    if score < 15.1:
        return "minimal"
    if score < 83.7:
        return "ok"
    if score < 84.1:
        return "elevated"
    return "low"
