"""Throttle records: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleRecordStatus(StrEnum):
    """Where a throttle record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ThrottleRecord:
    """A throttle record as the throttle team keeps it."""

    code: str
    label: str
    bytes_scanned: int
    version: int
    title: str
    accuracy: float
    ratio: float
    visible: bool
    status: ThrottleRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ThrottleRecordStatus) -> bool:
        match self.status:
            case ThrottleRecordStatus.CREATED:
                match next_:
                    case ThrottleRecordStatus.PUBLISHED | ThrottleRecordStatus.RETIRED:
                        return True
                return False
            case ThrottleRecordStatus.VALIDATED:
                match next_:
                    case ThrottleRecordStatus.PUBLISHED | ThrottleRecordStatus.RETIRED:
                        return True
                return False
            case ThrottleRecordStatus.PUBLISHED:
                match next_:
                    case ThrottleRecordStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) * self.ratio, 2)

    def copy(self) -> ThrottleRecord:
        return ThrottleRecord(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            version=self.version,
            title=self.title,
            accuracy=self.accuracy,
            ratio=self.ratio,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_throttle_record(code: str, label: str) -> ThrottleRecord:
    """Starts a throttle record in status created."""
    return ThrottleRecord(
        code=code,
        label=label,
        bytes_scanned=0,
        version=0,
        title="",
        accuracy=0.0,
        ratio=0.0,
        visible=False,
        status=ThrottleRecordStatus.CREATED,
    )


class ThrottleRecordRule(Protocol):
    """A rule a throttle record must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleRecord) -> list[str]: ...


@dataclass
class ThrottleRecordLabelLengthRule:
    max_length: int

    def check(self, item: ThrottleRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleRecordTitleLengthRule:
    max_length: int

    def check(self, item: ThrottleRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ThrottleRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class ThrottleRecordAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleRecord) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleRecordValidator:
    """Runs every rule of a throttle record."""

    rules: list[ThrottleRecordRule]

    def validate(self, item: ThrottleRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_record_validator() -> ThrottleRecordValidator:
    return ThrottleRecordValidator(
        rules=[ThrottleRecordLabelLengthRule(max_length=255), ThrottleRecordTitleLengthRule(max_length=16), ThrottleRecordAllowedCodeRule(allowed=[]), ThrottleRecordAccuracyRangeRule(min=5.7, max=1979.6)],
    )


class ThrottleRecordStore(Protocol):
    """Keeps throttle records by code."""

    def find(self, code: str) -> ThrottleRecord | None: ...

    def save(self, item: ThrottleRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleRecord]: ...


@dataclass
class MemoryThrottleRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleRecord]
    order: list[str]

    def find(self, code: str) -> ThrottleRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleRecord) -> None:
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

    def list(self) -> list[ThrottleRecord]:
        out: list[ThrottleRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_record_store() -> ThrottleRecordStore:
    return MemoryThrottleRecordStore(items={}, order=[])


@dataclass
class CachedThrottleRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleRecordStore
    entries: dict[str, ThrottleRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleRecord]:
        return self.inner.list()


def new_cached_throttle_record_store(
    inner: MemoryThrottleRecordStore,
    ttl: int,
    clock: Clock,
) -> ThrottleRecordStore:
    return CachedThrottleRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleRecordQuery:
    """Selects throttle records. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleRecord]) -> list[ThrottleRecord]:
        matched: list[ThrottleRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_records(store: ThrottleRecordStore, query: ThrottleRecordQuery) -> list[ThrottleRecord]:
    return query.apply(store.list())


class ThrottleRecordModifier(Protocol):
    """One step of the throttle record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleRecord, value: float) -> float: ...


@dataclass
class RoundingThrottleRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedThrottleRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumThrottleRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ThrottleRecordRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ThrottleRecord, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class ThrottleRecordEngine:
    """Runs the throttle record steps in order and keeps a trace of each."""

    steps: list[ThrottleRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ThrottleRecord) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[ThrottleRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_throttle_record_engine(flags: Registry) -> ThrottleRecordEngine:
    return ThrottleRecordEngine(
        steps=[RoundingThrottleRecordAdjuster(step=0.5), FlaggedThrottleRecordAdjuster(flags=flags, flag="throttle-record-primary", percent=-8.9), MinimumThrottleRecordAdjuster(minimum=13.0), ThrottleRecordRatioOffsetAdjuster(weight=1.3)],
        trace=[],
        floor=0.6,
        ceiling=26785.2,
    )


@dataclass
class ThrottleRecordCoordinator:
    """Moves throttle records through their life cycle and keeps a journal of what it did."""

    store: ThrottleRecordStore
    validator: ThrottleRecordValidator
    clock: Clock
    journal: list[str]
    engine: ThrottleRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleRecordStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleRecordStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle record {code} not found")
        result = self.engine.run(item)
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


def new_throttle_record_coordinator(
    store: ThrottleRecordStore,
    clock: Clock,
    flags: Registry,
) -> ThrottleRecordCoordinator:
    return ThrottleRecordCoordinator(
        store=store,
        validator=default_throttle_record_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_record_engine(flags),
    )


def throttle_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def throttle_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_throttle_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_throttle_record_code(code: str) -> str:
    """Puts a throttle record code in its canonical TR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TR-"):
        return clean
    return f"TR-{clean.replace(' ', '-')}"
