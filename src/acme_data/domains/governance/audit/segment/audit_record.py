"""Audit records: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AuditRecordStatus(StrEnum):
    """Where a audit record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AuditRecord:
    """The record of a audit record and its current status."""

    code: str
    title: str
    ceiling: float
    currency: str
    label: str
    visible: bool
    threshold: float
    status: AuditRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AuditRecordStatus) -> bool:
        match self.status:
            case AuditRecordStatus.DRAFT:
                return next_ == AuditRecordStatus.PENDING or next_ == AuditRecordStatus.SUSPENDED
            case AuditRecordStatus.PENDING:
                return next_ == AuditRecordStatus.SUSPENDED or next_ == AuditRecordStatus.CLOSED
            case AuditRecordStatus.ACTIVE:
                match next_:
                    case AuditRecordStatus.CLOSED:
                        return True
                return False
            case AuditRecordStatus.SUSPENDED:
                return next_ == AuditRecordStatus.CLOSED
        return False

    def move_to(self, next_: AuditRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'audit record'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.threshold * self.ceiling, 2)

    def copy(self) -> AuditRecord:
        return AuditRecord(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            currency=self.currency,
            label=self.label,
            visible=self.visible,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_audit_record(code: str, title: str) -> AuditRecord:
    """Starts a audit record in status draft."""
    return AuditRecord(
        code=code,
        title=title,
        ceiling=0.0,
        currency="",
        label="",
        visible=False,
        threshold=0.0,
        status=AuditRecordStatus.DRAFT,
    )


class AuditRecordRule(Protocol):
    """A rule a audit record must pass. Check returns its problems, or none."""

    def check(self, item: AuditRecord) -> list[str]: ...


@dataclass
class AuditRecordCodeLengthRule:
    max_length: int

    def check(self, item: AuditRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditRecordRequiredTitleRule:
    message: str

    def check(self, item: AuditRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditRecordLabelLengthRule:
    max_length: int

    def check(self, item: AuditRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditRecordValidator:
    """Runs every rule of a audit record."""

    rules: list[AuditRecordRule]

    def validate(self, item: AuditRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_record_validator() -> AuditRecordValidator:
    return AuditRecordValidator(
        rules=[AuditRecordCodeLengthRule(max_length=120), AuditRecordRequiredTitleRule(message="audit record needs a value"), AuditRecordLabelLengthRule(max_length=120)],
    )


class AuditRecordStore(Protocol):
    """Keeps audit records by code."""

    def find(self, code: str) -> AuditRecord | None: ...

    def save(self, item: AuditRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditRecord]: ...


@dataclass
class MemoryAuditRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditRecord]
    order: list[str]

    def find(self, code: str) -> AuditRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditRecord) -> None:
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

    def list(self) -> list[AuditRecord]:
        out: list[AuditRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_record_store() -> AuditRecordStore:
    return MemoryAuditRecordStore(items={}, order=[])


@dataclass
class CachedAuditRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditRecordStore
    entries: dict[str, AuditRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditRecord]:
        return self.inner.list()


def new_cached_audit_record_store(inner: MemoryAuditRecordStore, ttl: int, clock: Clock) -> AuditRecordStore:
    return CachedAuditRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditRecordQuery:
    """Selects audit records. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditRecord]) -> list[AuditRecord]:
        matched: list[AuditRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_records(store: AuditRecordStore, query: AuditRecordQuery) -> list[AuditRecord]:
    return query.apply(store.list())


class AuditRecordModifier(Protocol):
    """One step of the audit record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditRecord, value: float) -> float: ...


@dataclass
class RoundingAuditRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AuditRecordCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: AuditRecord, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class MinimumAuditRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAuditRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAuditRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AuditRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AuditRecordEngine:
    """Runs the audit record steps in order and keeps a trace of each."""

    steps: list[AuditRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AuditRecord) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_audit_record_engine() -> AuditRecordEngine:
    return AuditRecordEngine(
        steps=[RoundingAuditRecordAdjuster(step=5.0), AuditRecordCeilingOffsetAdjuster(weight=1.88), MinimumAuditRecordAdjuster(minimum=10.0), PercentAuditRecordAdjuster(percent=7.0), CapAuditRecordAdjuster(cap=19441.0)],
        trace=[],
        floor=2.9,
        ceiling=76486.3,
    )


@dataclass
class AuditRecordView:
    """How screens and exports show a audit record."""

    code_text: str
    title: str
    ceiling_text: str
    currency: str
    label: str
    visible_text: str
    threshold_text: str
    status_label: str


def to_audit_record_view(item: AuditRecord) -> AuditRecordView:
    return AuditRecordView(
        code_text=item.code,
        title=truncate(item.title, 40),
        ceiling_text=format(item.ceiling, ".2f"),
        currency=item.currency,
        label=item.label,
        visible_text=f"{item.visible}",
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_audit_record_views(items: list[AuditRecord]) -> list[AuditRecordView]:
    views: list[AuditRecordView] = []
    for item in items:
        views.append(to_audit_record_view(item))
    return views


def sum_audit_record_view(view: AuditRecordView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_threshold = float(view.threshold_text)
    return parsed_ceiling + parsed_threshold


def normalize_audit_record_code(code: str) -> str:
    """Puts a audit record code in its canonical AR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AR-"):
        return clean
    return f"AR-{clean.replace(' ', '-')}"


def probe_audit_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_audit_record(score: float) -> str:
    """Names the band a audit record score falls in."""
    if score < 77.8:
        return "medium"
    if score < 78.7:
        return "low"
    return "elevated"


def merge_audit_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
