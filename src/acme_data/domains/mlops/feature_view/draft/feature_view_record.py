"""Feature view records: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.agreement.evaluation_plan import EvaluationPlan
from acme_data.domains.mlops.evaluation.agreement.evaluation_request import evaluation_request_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class FeatureViewRecordStatus(StrEnum):
    """Where a feature view record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FeatureViewRecord:
    """One feature view record, with what the planners need to act on it."""

    code: str
    title: str
    maximum: float
    freshness_hours: int
    tags: list[str]
    weight: float
    capacity: int
    timezone: str
    starts_at: int
    bytes_scanned: int
    score: float
    status: FeatureViewRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewRecordStatus) -> bool:
        match self.status:
            case FeatureViewRecordStatus.CREATED:
                return next_ == FeatureViewRecordStatus.PUBLISHED or next_ == FeatureViewRecordStatus.RETIRED
            case FeatureViewRecordStatus.VALIDATED:
                match next_:
                    case FeatureViewRecordStatus.PUBLISHED | FeatureViewRecordStatus.RETIRED:
                        return True
                return False
            case FeatureViewRecordStatus.PUBLISHED:
                return next_ == FeatureViewRecordStatus.RETIRED
        return False

    def move_to(self, next_: FeatureViewRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(self.score * float(self.freshness_hours), 2)

    def copy(self) -> FeatureViewRecord:
        return FeatureViewRecord(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            freshness_hours=self.freshness_hours,
            tags=self.tags,
            weight=self.weight,
            capacity=self.capacity,
            timezone=self.timezone,
            starts_at=self.starts_at,
            bytes_scanned=self.bytes_scanned,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_feature_view_record(code: str, title: str) -> FeatureViewRecord:
    """Starts a feature view record in status created."""
    return FeatureViewRecord(
        code=code,
        title=title,
        maximum=0.0,
        freshness_hours=0,
        tags=[],
        weight=0.0,
        capacity=0,
        timezone="",
        starts_at=0,
        bytes_scanned=0,
        score=0.0,
        status=FeatureViewRecordStatus.CREATED,
    )


class FeatureViewRecordRule(Protocol):
    """A rule a feature view record must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewRecord) -> list[str]: ...


@dataclass
class FeatureViewRecordMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewRecord) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewRecordTitleLengthRule:
    max_length: int

    def check(self, item: FeatureViewRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewRecordFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewRecord) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewRecordCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewRecordValidator:
    """Runs every rule of a feature view record."""

    rules: list[FeatureViewRecordRule]

    def validate(self, item: FeatureViewRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_record_validator() -> FeatureViewRecordValidator:
    return FeatureViewRecordValidator(
        rules=[FeatureViewRecordMaximumRangeRule(min=5.8, max=1877.3), FeatureViewRecordTitleLengthRule(max_length=32), FeatureViewRecordFreshnessHoursRangeRule(min=64, max=86400), FeatureViewRecordCodePrefixRule(prefix="ACM")],
    )


class FeatureViewRecordStore(Protocol):
    """Keeps feature view records by code."""

    def find(self, code: str) -> FeatureViewRecord | None: ...

    def save(self, item: FeatureViewRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewRecord]: ...


@dataclass
class MemoryFeatureViewRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewRecord]
    order: list[str]

    def find(self, code: str) -> FeatureViewRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewRecord) -> None:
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

    def list(self) -> list[FeatureViewRecord]:
        out: list[FeatureViewRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_record_store() -> FeatureViewRecordStore:
    return MemoryFeatureViewRecordStore(items={}, order=[])


@dataclass
class CachedFeatureViewRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewRecordStore
    entries: dict[str, FeatureViewRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewRecord]:
        return self.inner.list()


def new_cached_feature_view_record_store(
    inner: MemoryFeatureViewRecordStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewRecordStore:
    return CachedFeatureViewRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewRecordQuery:
    """Selects feature view records. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewRecord]) -> list[FeatureViewRecord]:
        matched: list[FeatureViewRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_records(
    store: FeatureViewRecordStore,
    query: FeatureViewRecordQuery,
) -> list[FeatureViewRecord]:
    return query.apply(store.list())


class FeatureViewRecordAdjuster(Protocol):
    """One step of the feature view record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewRecord, value: float) -> float: ...


@dataclass
class TieredFeatureViewRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFeatureViewRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleFeatureViewRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FeatureViewRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FeatureViewRecordEngine:
    """Runs the feature view record steps in order and keeps a trace of each."""

    steps: list[FeatureViewRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FeatureViewRecord) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_feature_view_record_engine() -> FeatureViewRecordEngine:
    return FeatureViewRecordEngine(
        steps=[TieredFeatureViewRecordAdjuster(bounds=[4054.0, 5669.0, 5693.0], rates=[0.82, 1.14, 1.05]), CapFeatureViewRecordAdjuster(cap=19282.0), TitleFeatureViewRecordAdjuster(factors={"east": 1.4})],
        trace=[],
        floor=1.0,
        ceiling=27364.6,
    )


@dataclass
class FeatureViewRecordView:
    """How screens and exports show a feature view record."""

    code: str
    title: str
    maximum: str
    freshness_hours: str
    weight: str
    capacity: str
    timezone_text: str
    starts_at: str
    bytes_scanned: str
    score: str
    status_label: str


def to_feature_view_record_view(item: FeatureViewRecord) -> FeatureViewRecordView:
    return FeatureViewRecordView(
        code=item.code,
        title=item.title,
        maximum=format(item.maximum, ".2f"),
        freshness_hours=str(item.freshness_hours),
        weight=format(item.weight, ".2f"),
        capacity=str(item.capacity),
        timezone_text=truncate(item.timezone, 40),
        starts_at=str(item.starts_at),
        bytes_scanned=str(item.bytes_scanned),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_record_views(items: list[FeatureViewRecord]) -> list[FeatureViewRecordView]:
    views: list[FeatureViewRecordView] = []
    for item in items:
        views.append(to_feature_view_record_view(item))
    return views


def sum_feature_view_record_view(view: FeatureViewRecordView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_weight = float(view.weight)
    return parsed_maximum + float(parsed_freshness_hours) + parsed_weight


@dataclass
class FeatureViewRecordManager:
    """Moves feature view records through their life cycle and keeps a journal of what it did."""

    store: FeatureViewRecordStore
    validator: FeatureViewRecordValidator
    clock: Clock
    journal: list[str]
    engine: FeatureViewRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view record {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewRecordStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewRecordStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view record {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_feature_view_record_manager(store: FeatureViewRecordStore, clock: Clock) -> FeatureViewRecordManager:
    return FeatureViewRecordManager(
        store=store,
        validator=default_feature_view_record_validator(),
        clock=clock,
        journal=[],
        engine=default_feature_view_record_engine(),
    )


def normalize_feature_view_record_code(code: str) -> str:
    """Puts a feature view record code in its canonical FVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVR-"):
        return clean
    return f"FVR-{clean.replace(' ', '-')}"


def feature_view_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_evaluation_plans_for_record(items: list[EvaluationPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_feature_view_records_from_plan(items: list[EvaluationPlan]) -> list[FeatureViewRecord]:
    out: list[FeatureViewRecord] = []
    for item in items:
        derived = new_feature_view_record(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_feature_view_record(item: FeatureViewRecord) -> str:
    return evaluation_request_bucket(item.net_volume())
