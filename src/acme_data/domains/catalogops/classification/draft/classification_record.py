"""Classification records: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class ClassificationRecordStatus(StrEnum):
    """Where a classification record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ClassificationRecord:
    """A classification record. Its code is unique within a tenant."""

    code: str
    label: str
    duration_minutes: int
    sequence: int
    job_id: str
    segment: str
    feature_name: str
    budget: float
    status: ClassificationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ClassificationRecordStatus) -> bool:
        match self.status:
            case ClassificationRecordStatus.NEW:
                match next_:
                    case ClassificationRecordStatus.QUEUED:
                        return True
                return False
            case ClassificationRecordStatus.QUEUED:
                return next_ == ClassificationRecordStatus.RUNNING
            case ClassificationRecordStatus.RUNNING:
                match next_:
                    case ClassificationRecordStatus.FAILED:
                        return True
                return False
            case ClassificationRecordStatus.DONE:
                match next_:
                    case ClassificationRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.sequence) - self.budget, 2)

    def copy(self) -> ClassificationRecord:
        return ClassificationRecord(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            sequence=self.sequence,
            job_id=self.job_id,
            segment=self.segment,
            feature_name=self.feature_name,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_classification_record(code: str, label: str) -> ClassificationRecord:
    """Starts a classification record in status new."""
    return ClassificationRecord(
        code=code,
        label=label,
        duration_minutes=0,
        sequence=0,
        job_id="",
        segment="",
        feature_name="",
        budget=0.0,
        status=ClassificationRecordStatus.NEW,
    )


class ClassificationRecordRule(Protocol):
    """A rule a classification record must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationRecord) -> list[str]: ...


@dataclass
class ClassificationRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ClassificationRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ClassificationRecordSegmentLengthRule:
    max_length: int

    def check(self, item: ClassificationRecord) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationRecordRequiredCodeRule:
    message: str

    def check(self, item: ClassificationRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationRecordBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationRecord) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ClassificationRecordRequiredJobIdRule:
    message: str

    def check(self, item: ClassificationRecord) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationRecordCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationRecordValidator:
    """Runs every rule of a classification record."""

    rules: list[ClassificationRecordRule]

    def validate(self, item: ClassificationRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_record_validator() -> ClassificationRecordValidator:
    return ClassificationRecordValidator(
        rules=[ClassificationRecordAllowedCodeRule(allowed=["fallback", "lenient"]), ClassificationRecordSegmentLengthRule(max_length=64), ClassificationRecordRequiredCodeRule(message="classification record needs this field"), ClassificationRecordBudgetRangeRule(min=6.2, max=4447.1), ClassificationRecordRequiredJobIdRule(message="classification record needs an entry"), ClassificationRecordCodePrefixRule(prefix="Q")],
    )


class ClassificationRecordStore(Protocol):
    """Keeps classification records by code."""

    def find(self, code: str) -> ClassificationRecord | None: ...

    def save(self, item: ClassificationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationRecord]: ...


@dataclass
class MemoryClassificationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationRecord]
    order: list[str]

    def find(self, code: str) -> ClassificationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationRecord) -> None:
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

    def list(self) -> list[ClassificationRecord]:
        out: list[ClassificationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_record_store() -> ClassificationRecordStore:
    return MemoryClassificationRecordStore(items={}, order=[])


@dataclass
class CachedClassificationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationRecordStore
    entries: dict[str, ClassificationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationRecord]:
        return self.inner.list()


def new_cached_classification_record_store(
    inner: MemoryClassificationRecordStore,
    ttl: int,
    clock: Clock,
) -> ClassificationRecordStore:
    return CachedClassificationRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationRecordQuery:
    """Selects classification records. Empty fields match all."""

    segment: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationRecord) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationRecord]) -> list[ClassificationRecord]:
        matched: list[ClassificationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_records(
    store: ClassificationRecordStore,
    query: ClassificationRecordQuery,
) -> list[ClassificationRecord]:
    return query.apply(store.list())


class ClassificationRecordAdjuster(Protocol):
    """One step of the classification record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationRecord, value: float) -> float: ...


@dataclass
class MinimumClassificationRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ClassificationRecordBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: ClassificationRecord, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class PercentClassificationRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapClassificationRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentClassificationRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ClassificationRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ClassificationRecordEngine:
    """Runs the classification record steps in order and keeps a trace of each."""

    steps: list[ClassificationRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ClassificationRecord) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_classification_record_engine() -> ClassificationRecordEngine:
    return ClassificationRecordEngine(
        steps=[MinimumClassificationRecordAdjuster(minimum=11.6), ClassificationRecordBudgetOffsetAdjuster(weight=1.25), PercentClassificationRecordAdjuster(percent=0.2), CapClassificationRecordAdjuster(cap=1195.0), SegmentClassificationRecordAdjuster(factors={"online": 0.85, "retail": 1.08, "south": 1.34})],
        trace=[],
        floor=1.8,
        ceiling=20998.2,
    )


@dataclass
class ClassificationRecordView:
    """How screens and exports show a classification record."""

    code_text: str
    label_text: str
    duration_minutes: str
    sequence: str
    job_id: str
    segment: str
    feature_name: str
    budget_text: str
    status_label: str


def to_classification_record_view(item: ClassificationRecord) -> ClassificationRecordView:
    return ClassificationRecordView(
        code_text=truncate(item.code, 80),
        label_text=item.label,
        duration_minutes=str(item.duration_minutes),
        sequence=str(item.sequence),
        job_id=item.job_id,
        segment=item.segment,
        feature_name=item.feature_name,
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_classification_record_views(items: list[ClassificationRecord]) -> list[ClassificationRecordView]:
    views: list[ClassificationRecordView] = []
    for item in items:
        views.append(to_classification_record_view(item))
    return views


def sum_classification_record_view(view: ClassificationRecordView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_sequence = int(view.sequence)
    parsed_budget = float(view.budget_text)
    return float(parsed_duration_minutes) + float(parsed_sequence) + parsed_budget


@dataclass
class ClassificationRecordDesk:
    """Moves classification records through their life cycle and keeps a journal of what it did."""

    store: ClassificationRecordStore
    validator: ClassificationRecordValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationRecordStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationRecordStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification record {code} not found")
        result = self.engine.price(item)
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


def new_classification_record_desk(store: ClassificationRecordStore, clock: Clock) -> ClassificationRecordDesk:
    return ClassificationRecordDesk(
        store=store,
        validator=default_classification_record_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_record_engine(),
    )


def classify_classification_record(score: float) -> str:
    """Names the band a classification record score falls in."""
    if score < 41.0:
        return "high"
    if score < 62.7:
        return "minimal"
    if score < 82.5:
        return "critical"
    return "low"


def merge_classification_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_classification_record_code(code: str) -> str:
    """Puts a classification record code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def classification_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
