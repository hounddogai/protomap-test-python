"""Manual parameter records: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class ManualParameterRecordStatus(StrEnum):
    """Where a manual parameter record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualParameterRecord:
    """The record of a manual parameter record and its current status."""

    code: str
    name: str
    drift: float
    weight: float
    external_ref: str
    sample_rate: float
    job_id: str
    bytes_scanned: int
    partition: str
    minimum: float
    status: ManualParameterRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualParameterRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualParameterRecordStatus) -> bool:
        match self.status:
            case ManualParameterRecordStatus.PROPOSED:
                return next_ == ManualParameterRecordStatus.APPROVED
            case ManualParameterRecordStatus.APPROVED:
                match next_:
                    case ManualParameterRecordStatus.REJECTED | ManualParameterRecordStatus.WITHDRAWN:
                        return True
                return False
            case ManualParameterRecordStatus.REJECTED:
                return next_ == ManualParameterRecordStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualParameterRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual parameter record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.sample_rate - self.drift, 2)

    def copy(self) -> ManualParameterRecord:
        return ManualParameterRecord(
            code=self.code,
            name=self.name,
            drift=self.drift,
            weight=self.weight,
            external_ref=self.external_ref,
            sample_rate=self.sample_rate,
            job_id=self.job_id,
            bytes_scanned=self.bytes_scanned,
            partition=self.partition,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_parameter_record(code: str, name: str) -> ManualParameterRecord:
    """Starts a manual parameter record in status proposed."""
    return ManualParameterRecord(
        code=code,
        name=name,
        drift=0.0,
        weight=0.0,
        external_ref="",
        sample_rate=0.0,
        job_id="",
        bytes_scanned=0,
        partition="",
        minimum=0.0,
        status=ManualParameterRecordStatus.PROPOSED,
    )


class ManualParameterRecordRule(Protocol):
    """A rule a manual parameter record must pass. Check returns its problems, or none."""

    def check(self, item: ManualParameterRecord) -> list[str]: ...


@dataclass
class ManualParameterRecordRequiredCodeRule:
    message: str

    def check(self, item: ManualParameterRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualParameterRecordNameLengthRule:
    max_length: int

    def check(self, item: ManualParameterRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualParameterRecordWeightRangeRule:
    min: float
    max: float

    def check(self, item: ManualParameterRecord) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ManualParameterRecordValidator:
    """Runs every rule of a manual parameter record."""

    rules: list[ManualParameterRecordRule]

    def validate(self, item: ManualParameterRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualParameterRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualParameterRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_parameter_record_validator() -> ManualParameterRecordValidator:
    return ManualParameterRecordValidator(
        rules=[ManualParameterRecordRequiredCodeRule(message="manual parameter record needs a value"), ManualParameterRecordNameLengthRule(max_length=3600), ManualParameterRecordWeightRangeRule(min=2.5, max=876.8)],
    )


class ManualParameterRecordStore(Protocol):
    """Keeps manual parameter records by code."""

    def find(self, code: str) -> ManualParameterRecord | None: ...

    def save(self, item: ManualParameterRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualParameterRecord]: ...


@dataclass
class MemoryManualParameterRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualParameterRecord]
    order: list[str]

    def find(self, code: str) -> ManualParameterRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualParameterRecord) -> None:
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

    def list(self) -> list[ManualParameterRecord]:
        out: list[ManualParameterRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_parameter_record_store() -> ManualParameterRecordStore:
    return MemoryManualParameterRecordStore(items={}, order=[])


@dataclass
class CachedManualParameterRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualParameterRecordStore
    entries: dict[str, ManualParameterRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualParameterRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualParameterRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualParameterRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualParameterRecord]:
        return self.inner.list()


def new_cached_manual_parameter_record_store(
    inner: MemoryManualParameterRecordStore,
    ttl: int,
    clock: Clock,
) -> ManualParameterRecordStore:
    return CachedManualParameterRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualParameterRecordQuery:
    """Selects manual parameter records. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualParameterRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualParameterRecord]) -> list[ManualParameterRecord]:
        matched: list[ManualParameterRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_parameter_records(
    store: ManualParameterRecordStore,
    query: ManualParameterRecordQuery,
) -> list[ManualParameterRecord]:
    return query.apply(store.list())


class ManualParameterRecordStep(Protocol):
    """One step of the manual parameter record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualParameterRecord, value: float) -> float: ...


@dataclass
class TieredManualParameterRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualParameterRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualParameterRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualParameterRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualParameterRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualParameterRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualParameterRecordEngine:
    """Runs the manual parameter record steps in order and keeps a trace of each."""

    steps: list[ManualParameterRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualParameterRecord) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[ManualParameterRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_parameter_record_engine(flags: Registry) -> ManualParameterRecordEngine:
    return ManualParameterRecordEngine(
        steps=[TieredManualParameterRecordAdjuster(bounds=[6080.0, 6750.0], rates=[0.81, 0.84]), CapManualParameterRecordAdjuster(cap=26772.0), FlaggedManualParameterRecordAdjuster(flags=flags, flag="manual-parameter-record-default", percent=9.0)],
        trace=[],
        floor=3.7,
        ceiling=27851.6,
    )


@dataclass
class ManualParameterRecordView:
    """How screens and exports show a manual parameter record."""

    code: str
    name_text: str
    drift_text: str
    weight: str
    external_ref: str
    sample_rate: str
    job_id_text: str
    bytes_scanned_text: str
    partition_text: str
    minimum: str
    status_label: str


def to_manual_parameter_record_view(item: ManualParameterRecord) -> ManualParameterRecordView:
    return ManualParameterRecordView(
        code=item.code,
        name_text=truncate(item.name, 64),
        drift_text=format(item.drift, ".2f"),
        weight=format(item.weight, ".2f"),
        external_ref=truncate(item.external_ref, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        job_id_text=item.job_id,
        bytes_scanned_text=str(item.bytes_scanned),
        partition_text=item.partition,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_parameter_record_views(items: list[ManualParameterRecord]) -> list[ManualParameterRecordView]:
    views: list[ManualParameterRecordView] = []
    for item in items:
        views.append(to_manual_parameter_record_view(item))
    return views


def sum_manual_parameter_record_view(view: ManualParameterRecordView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_weight = float(view.weight)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_drift + parsed_weight + parsed_sample_rate


@dataclass
class ManualParameterRecordCoordinator:
    """Moves manual parameter records through their life cycle and keeps a journal of what it did."""

    store: ManualParameterRecordStore
    validator: ManualParameterRecordValidator
    clock: Clock
    journal: list[str]
    engine: ManualParameterRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualParameterRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualParameterRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter record {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_parameter_record_coordinator(
    store: ManualParameterRecordStore,
    clock: Clock,
    flags: Registry,
) -> ManualParameterRecordCoordinator:
    return ManualParameterRecordCoordinator(
        store=store,
        validator=default_manual_parameter_record_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_parameter_record_engine(flags),
    )


def merge_manual_parameter_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_parameter_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_manual_parameter_record(score: float) -> str:
    """Names the band a manual parameter record score falls in."""
    if score < 22.4:
        return "watch"
    if score < 23.6:
        return "elevated"
    if score < 74.6:
        return "medium"
    if score < 98.0:
        return "critical"
    return "ok"
