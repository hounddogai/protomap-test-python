"""Legacy shadow records: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class LegacyShadowRecordStatus(StrEnum):
    """Where a legacy shadow record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyShadowRecord:
    """A legacy shadow record as the shadow team keeps it."""

    code: str
    title: str
    sample_rate: float
    archived: bool
    drift: float
    accuracy: float
    column: str
    external_ref: str
    null_ratio: float
    job_id: str
    minimum: float
    status: LegacyShadowRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyShadowRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyShadowRecordStatus) -> bool:
        match self.status:
            case LegacyShadowRecordStatus.IDLE:
                match next_:
                    case LegacyShadowRecordStatus.READY | LegacyShadowRecordStatus.STOPPED:
                        return True
                return False
            case LegacyShadowRecordStatus.WARMING:
                return next_ == LegacyShadowRecordStatus.READY
            case LegacyShadowRecordStatus.READY:
                match next_:
                    case LegacyShadowRecordStatus.STOPPED:
                        return True
                return False
            case LegacyShadowRecordStatus.DRAINING:
                match next_:
                    case LegacyShadowRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyShadowRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy shadow record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_volume(self) -> float:
        return round(self.null_ratio + self.drift, 2)

    def copy(self) -> LegacyShadowRecord:
        return LegacyShadowRecord(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            archived=self.archived,
            drift=self.drift,
            accuracy=self.accuracy,
            column=self.column,
            external_ref=self.external_ref,
            null_ratio=self.null_ratio,
            job_id=self.job_id,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_shadow_record(code: str, title: str) -> LegacyShadowRecord:
    """Starts a legacy shadow record in status idle."""
    return LegacyShadowRecord(
        code=code,
        title=title,
        sample_rate=0.0,
        archived=False,
        drift=0.0,
        accuracy=0.0,
        column="",
        external_ref="",
        null_ratio=0.0,
        job_id="",
        minimum=0.0,
        status=LegacyShadowRecordStatus.IDLE,
    )


class LegacyShadowRecordRule(Protocol):
    """A rule a legacy shadow record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyShadowRecord) -> list[str]: ...


@dataclass
class LegacyShadowRecordTitleLengthRule:
    max_length: int

    def check(self, item: LegacyShadowRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyShadowRecordAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: LegacyShadowRecord) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyShadowRecordArchivedGuardRule:
    limit: float

    def check(self, item: LegacyShadowRecord) -> list[str]:
        if item.archived and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while archived"]
        return []


@dataclass
class LegacyShadowRecordValidator:
    """Runs every rule of a legacy shadow record."""

    rules: list[LegacyShadowRecordRule]

    def validate(self, item: LegacyShadowRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyShadowRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyShadowRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_shadow_record_validator() -> LegacyShadowRecordValidator:
    return LegacyShadowRecordValidator(
        rules=[LegacyShadowRecordTitleLengthRule(max_length=16), LegacyShadowRecordAccuracyRangeRule(min=4.1, max=3248.2), LegacyShadowRecordArchivedGuardRule(limit=8.9)],
    )


class LegacyShadowRecordStore(Protocol):
    """Keeps legacy shadow records by code."""

    def find(self, code: str) -> LegacyShadowRecord | None: ...

    def save(self, item: LegacyShadowRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyShadowRecord]: ...


@dataclass
class MemoryLegacyShadowRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyShadowRecord]
    order: list[str]

    def find(self, code: str) -> LegacyShadowRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyShadowRecord) -> None:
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

    def list(self) -> list[LegacyShadowRecord]:
        out: list[LegacyShadowRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_shadow_record_store() -> LegacyShadowRecordStore:
    return MemoryLegacyShadowRecordStore(items={}, order=[])


@dataclass
class CachedLegacyShadowRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyShadowRecordStore
    entries: dict[str, LegacyShadowRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyShadowRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyShadowRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyShadowRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyShadowRecord]:
        return self.inner.list()


def new_cached_legacy_shadow_record_store(
    inner: MemoryLegacyShadowRecordStore,
    ttl: int,
    clock: Clock,
) -> LegacyShadowRecordStore:
    return CachedLegacyShadowRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyShadowRecordQuery:
    """Selects legacy shadow records. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyShadowRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyShadowRecord]) -> list[LegacyShadowRecord]:
        matched: list[LegacyShadowRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_shadow_records(
    store: LegacyShadowRecordStore,
    query: LegacyShadowRecordQuery,
) -> list[LegacyShadowRecord]:
    return query.apply(store.list())


class LegacyShadowRecordAdjuster(Protocol):
    """One step of the legacy shadow record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyShadowRecord, value: float) -> float: ...


@dataclass
class CapLegacyShadowRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyShadowRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyShadowRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyShadowRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLegacyShadowRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyShadowRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyShadowRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyShadowRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyShadowRecordEngine:
    """Runs the legacy shadow record steps in order and keeps a trace of each."""

    steps: list[LegacyShadowRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyShadowRecord) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[LegacyShadowRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_shadow_record_engine(flags: Registry) -> LegacyShadowRecordEngine:
    return LegacyShadowRecordEngine(
        steps=[CapLegacyShadowRecordAdjuster(cap=27042.0), PercentLegacyShadowRecordAdjuster(percent=24.0), FlaggedLegacyShadowRecordAdjuster(flags=flags, flag="legacy-shadow-record-tiered", percent=-2.7), TieredLegacyShadowRecordAdjuster(bounds=[2200.0, 6715.0], rates=[1.12, 0.93])],
        trace=[],
        floor=4.9,
        ceiling=59121.5,
    )


@dataclass
class LegacyShadowRecordView:
    """How screens and exports show a legacy shadow record."""

    code: str
    title_text: str
    sample_rate: str
    archived: str
    drift: str
    accuracy_text: str
    column: str
    external_ref: str
    null_ratio_text: str
    job_id: str
    minimum_text: str
    status_label: str


def to_legacy_shadow_record_view(item: LegacyShadowRecord) -> LegacyShadowRecordView:
    return LegacyShadowRecordView(
        code=truncate(item.code, 40),
        title_text=item.title,
        sample_rate=format(item.sample_rate, ".2f"),
        archived=f"{item.archived}",
        drift=format(item.drift, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        column=truncate(item.column, 64),
        external_ref=truncate(item.external_ref, 120),
        null_ratio_text=format(item.null_ratio, ".2f"),
        job_id=item.job_id,
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_shadow_record_views(items: list[LegacyShadowRecord]) -> list[LegacyShadowRecordView]:
    views: list[LegacyShadowRecordView] = []
    for item in items:
        views.append(to_legacy_shadow_record_view(item))
    return views


def sum_legacy_shadow_record_view(view: LegacyShadowRecordView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_drift = float(view.drift)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_sample_rate + parsed_drift + parsed_accuracy


@dataclass
class LegacyShadowRecordService:
    """Moves legacy shadow records through their life cycle and keeps a journal of what it did."""

    store: LegacyShadowRecordStore
    validator: LegacyShadowRecordValidator
    clock: Clock
    journal: list[str]
    engine: LegacyShadowRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy shadow record {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyShadowRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy shadow record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyShadowRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy shadow record {code} not found")
        result = self.engine.run(item)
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


def new_legacy_shadow_record_service(
    store: LegacyShadowRecordStore,
    clock: Clock,
    flags: Registry,
) -> LegacyShadowRecordService:
    return LegacyShadowRecordService(
        store=store,
        validator=default_legacy_shadow_record_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_shadow_record_engine(flags),
    )


def normalize_legacy_shadow_record_code(code: str) -> str:
    """Puts a legacy shadow record code in its canonical LSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSR-"):
        return clean
    return f"LSR-{clean.replace(' ', '-')}"


def classify_legacy_shadow_record(score: float) -> str:
    """Names the band a legacy shadow record score falls in."""
    if score < 15.9:
        return "low"
    if score < 60.8:
        return "medium"
    return "high"
