"""Global incident records: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalIncidentRecordStatus(StrEnum):
    """Where a global incident record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalIncidentRecord:
    """One global incident record, with what the planners need to act on it."""

    code: str
    label: str
    name: str
    reviewer: str
    archived: bool
    rate: float
    status: GlobalIncidentRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalIncidentRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalIncidentRecordStatus) -> bool:
        match self.status:
            case GlobalIncidentRecordStatus.REQUESTED:
                return next_ == GlobalIncidentRecordStatus.GRANTED
            case GlobalIncidentRecordStatus.GRANTED:
                match next_:
                    case GlobalIncidentRecordStatus.EXPIRED:
                        return True
                return False
            case GlobalIncidentRecordStatus.REVOKED:
                match next_:
                    case GlobalIncidentRecordStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalIncidentRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global incident record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global incident record'} {self.code}"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> GlobalIncidentRecord:
        return GlobalIncidentRecord(
            code=self.code,
            label=self.label,
            name=self.name,
            reviewer=self.reviewer,
            archived=self.archived,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_incident_record(code: str, label: str) -> GlobalIncidentRecord:
    """Starts a global incident record in status requested."""
    return GlobalIncidentRecord(
        code=code,
        label=label,
        name="",
        reviewer="",
        archived=False,
        rate=0.0,
        status=GlobalIncidentRecordStatus.REQUESTED,
    )


class GlobalIncidentRecordRule(Protocol):
    """A rule a global incident record must pass. Check returns its problems, or none."""

    def check(self, item: GlobalIncidentRecord) -> list[str]: ...


@dataclass
class GlobalIncidentRecordAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalIncidentRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class GlobalIncidentRecordCodeLengthRule:
    max_length: int

    def check(self, item: GlobalIncidentRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalIncidentRecordArchivedGuardRule:
    limit: float

    def check(self, item: GlobalIncidentRecord) -> list[str]:
        if item.archived and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while archived"]
        return []


@dataclass
class GlobalIncidentRecordValidator:
    """Runs every rule of a global incident record."""

    rules: list[GlobalIncidentRecordRule]

    def validate(self, item: GlobalIncidentRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalIncidentRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalIncidentRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_incident_record_validator() -> GlobalIncidentRecordValidator:
    return GlobalIncidentRecordValidator(
        rules=[GlobalIncidentRecordAllowedLabelRule(allowed=["global", "regional", "primary"]), GlobalIncidentRecordCodeLengthRule(max_length=120), GlobalIncidentRecordArchivedGuardRule(limit=6.5)],
    )


class GlobalIncidentRecordStore(Protocol):
    """Keeps global incident records by code."""

    def find(self, code: str) -> GlobalIncidentRecord | None: ...

    def save(self, item: GlobalIncidentRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalIncidentRecord]: ...


@dataclass
class MemoryGlobalIncidentRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalIncidentRecord]
    order: list[str]

    def find(self, code: str) -> GlobalIncidentRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalIncidentRecord) -> None:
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

    def list(self) -> list[GlobalIncidentRecord]:
        out: list[GlobalIncidentRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_incident_record_store() -> GlobalIncidentRecordStore:
    return MemoryGlobalIncidentRecordStore(items={}, order=[])


@dataclass
class CachedGlobalIncidentRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalIncidentRecordStore
    entries: dict[str, GlobalIncidentRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalIncidentRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalIncidentRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalIncidentRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalIncidentRecord]:
        return self.inner.list()


def new_cached_global_incident_record_store(
    inner: MemoryGlobalIncidentRecordStore,
    ttl: int,
    clock: Clock,
) -> GlobalIncidentRecordStore:
    return CachedGlobalIncidentRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalIncidentRecordQuery:
    """Selects global incident records. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalIncidentRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalIncidentRecord]) -> list[GlobalIncidentRecord]:
        matched: list[GlobalIncidentRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_incident_records(
    store: GlobalIncidentRecordStore,
    query: GlobalIncidentRecordQuery,
) -> list[GlobalIncidentRecord]:
    return query.apply(store.list())


class GlobalIncidentRecordModifier(Protocol):
    """One step of the global incident record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalIncidentRecord, value: float) -> float: ...


@dataclass
class FlaggedGlobalIncidentRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalIncidentRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalIncidentRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalIncidentRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGlobalIncidentRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalIncidentRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGlobalIncidentRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalIncidentRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalIncidentRecordEngine:
    """Runs the global incident record steps in order and keeps a trace of each."""

    steps: list[GlobalIncidentRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalIncidentRecord) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalIncidentRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_incident_record_engine(flags: Registry) -> GlobalIncidentRecordEngine:
    return GlobalIncidentRecordEngine(
        steps=[FlaggedGlobalIncidentRecordAdjuster(flags=flags, flag="global-incident-record-fallback", percent=5.6), RoundingGlobalIncidentRecordAdjuster(step=0.1), TieredGlobalIncidentRecordAdjuster(bounds=[1853.0, 3550.0], rates=[1.17, 0.96]), PercentGlobalIncidentRecordAdjuster(percent=15.1)],
        trace=[],
        floor=3.9,
        ceiling=43408.2,
    )


@dataclass
class GlobalIncidentRecordView:
    """How screens and exports show a global incident record."""

    code: str
    label_text: str
    name: str
    reviewer: str
    archived: str
    rate_text: str
    status_label: str


def to_global_incident_record_view(item: GlobalIncidentRecord) -> GlobalIncidentRecordView:
    return GlobalIncidentRecordView(
        code=item.code,
        label_text=item.label,
        name=item.name,
        reviewer=item.reviewer,
        archived=f"{item.archived}",
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_incident_record_views(items: list[GlobalIncidentRecord]) -> list[GlobalIncidentRecordView]:
    views: list[GlobalIncidentRecordView] = []
    for item in items:
        views.append(to_global_incident_record_view(item))
    return views


def sum_global_incident_record_view(view: GlobalIncidentRecordView) -> float:
    parsed_rate = float(view.rate_text)
    return parsed_rate


@dataclass
class GlobalIncidentRecordManager:
    """Moves global incident records through their life cycle and keeps a journal of what it did."""

    store: GlobalIncidentRecordStore
    validator: GlobalIncidentRecordValidator
    clock: Clock
    journal: list[str]
    engine: GlobalIncidentRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global incident record {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalIncidentRecordStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global incident record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalIncidentRecordStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global incident record {code} not found")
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


def new_global_incident_record_manager(
    store: GlobalIncidentRecordStore,
    clock: Clock,
    flags: Registry,
) -> GlobalIncidentRecordManager:
    return GlobalIncidentRecordManager(
        store=store,
        validator=default_global_incident_record_validator(),
        clock=clock,
        journal=[],
        engine=default_global_incident_record_engine(flags),
    )


def classify_global_incident_record(score: float) -> str:
    """Names the band a global incident record score falls in."""
    if score < 19.0:
        return "minimal"
    if score < 76.1:
        return "watch"
    if score < 91.8:
        return "low"
    return "ok"


def global_incident_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_incident_record_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def global_incident_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
