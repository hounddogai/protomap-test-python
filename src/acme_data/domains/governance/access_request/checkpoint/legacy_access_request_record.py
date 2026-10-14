"""Legacy access request records: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.variance.legacy_masking_rule_record import LegacyMaskingRuleRecord
from acme_data.domains.governance.masking_rule.variance.manual_masking_rule_variance import (
    manual_masking_rule_variance_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class LegacyAccessRequestRecordStatus(StrEnum):
    """Where a legacy access request record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyAccessRequestRecord:
    """The record of a legacy access request record and its current status."""

    code: str
    title: str
    visible: bool
    approved: bool
    minimum: float
    label: str
    quantity: int
    sequence: int
    dataset_id: str
    contact_email: str
    model_id: str
    status: LegacyAccessRequestRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAccessRequestRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyAccessRequestRecordStatus) -> bool:
        match self.status:
            case LegacyAccessRequestRecordStatus.REQUESTED:
                match next_:
                    case LegacyAccessRequestRecordStatus.GRANTED | LegacyAccessRequestRecordStatus.EXPIRED:
                        return True
                return False
            case LegacyAccessRequestRecordStatus.GRANTED:
                return next_ == LegacyAccessRequestRecordStatus.REVOKED
            case LegacyAccessRequestRecordStatus.REVOKED:
                match next_:
                    case LegacyAccessRequestRecordStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyAccessRequestRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy access request record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.sequence) - float(self.quantity), 2)

    def copy(self) -> LegacyAccessRequestRecord:
        return LegacyAccessRequestRecord(
            code=self.code,
            title=self.title,
            visible=self.visible,
            approved=self.approved,
            minimum=self.minimum,
            label=self.label,
            quantity=self.quantity,
            sequence=self.sequence,
            dataset_id=self.dataset_id,
            contact_email=self.contact_email,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_access_request_record(code: str, title: str) -> LegacyAccessRequestRecord:
    """Starts a legacy access request record in status requested."""
    return LegacyAccessRequestRecord(
        code=code,
        title=title,
        visible=False,
        approved=False,
        minimum=0.0,
        label="",
        quantity=0,
        sequence=0,
        dataset_id="",
        contact_email="",
        model_id="",
        status=LegacyAccessRequestRecordStatus.REQUESTED,
    )


class LegacyAccessRequestRecordRule(Protocol):
    """A rule a legacy access request record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyAccessRequestRecord) -> list[str]: ...


@dataclass
class LegacyAccessRequestRecordRequiredDatasetIdRule:
    message: str

    def check(self, item: LegacyAccessRequestRecord) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAccessRequestRecordSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LegacyAccessRequestRecord) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LegacyAccessRequestRecordQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyAccessRequestRecord) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class LegacyAccessRequestRecordCodePrefixRule:
    prefix: str

    def check(self, item: LegacyAccessRequestRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyAccessRequestRecordCodeLengthRule:
    max_length: int

    def check(self, item: LegacyAccessRequestRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyAccessRequestRecordValidator:
    """Runs every rule of a legacy access request record."""

    rules: list[LegacyAccessRequestRecordRule]

    def validate(self, item: LegacyAccessRequestRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyAccessRequestRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyAccessRequestRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_access_request_record_validator() -> LegacyAccessRequestRecordValidator:
    return LegacyAccessRequestRecordValidator(
        rules=[LegacyAccessRequestRecordRequiredDatasetIdRule(message="legacy access request record needs this field"), LegacyAccessRequestRecordSequenceRangeRule(min=32, max=64), LegacyAccessRequestRecordQuantityRangeRule(min=16, max=16), LegacyAccessRequestRecordCodePrefixRule(prefix="ACM"), LegacyAccessRequestRecordCodeLengthRule(max_length=120)],
    )


class LegacyAccessRequestRecordStore(Protocol):
    """Keeps legacy access request records by code."""

    def find(self, code: str) -> LegacyAccessRequestRecord | None: ...

    def save(self, item: LegacyAccessRequestRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyAccessRequestRecord]: ...


@dataclass
class MemoryLegacyAccessRequestRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyAccessRequestRecord]
    order: list[str]

    def find(self, code: str) -> LegacyAccessRequestRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyAccessRequestRecord) -> None:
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

    def list(self) -> list[LegacyAccessRequestRecord]:
        out: list[LegacyAccessRequestRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_access_request_record_store() -> LegacyAccessRequestRecordStore:
    return MemoryLegacyAccessRequestRecordStore(items={}, order=[])


@dataclass
class CachedLegacyAccessRequestRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyAccessRequestRecordStore
    entries: dict[str, LegacyAccessRequestRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyAccessRequestRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyAccessRequestRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyAccessRequestRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyAccessRequestRecord]:
        return self.inner.list()


def new_cached_legacy_access_request_record_store(
    inner: MemoryLegacyAccessRequestRecordStore,
    ttl: int,
    clock: Clock,
) -> LegacyAccessRequestRecordStore:
    return CachedLegacyAccessRequestRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyAccessRequestRecordQuery:
    """Selects legacy access request records. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyAccessRequestRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyAccessRequestRecord]) -> list[LegacyAccessRequestRecord]:
        matched: list[LegacyAccessRequestRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_access_request_records(
    store: LegacyAccessRequestRecordStore,
    query: LegacyAccessRequestRecordQuery,
) -> list[LegacyAccessRequestRecord]:
    return query.apply(store.list())


class LegacyAccessRequestRecordStep(Protocol):
    """One step of the legacy access request record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyAccessRequestRecord, value: float) -> float: ...


@dataclass
class FlaggedLegacyAccessRequestRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyAccessRequestRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLegacyAccessRequestRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyAccessRequestRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLegacyAccessRequestRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyAccessRequestRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyAccessRequestRecordSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: LegacyAccessRequestRecord, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class LegacyAccessRequestRecordEngine:
    """Runs the legacy access request record steps in order and keeps a trace of each."""

    steps: list[LegacyAccessRequestRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyAccessRequestRecord) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyAccessRequestRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_access_request_record_engine(flags: Registry) -> LegacyAccessRequestRecordEngine:
    return LegacyAccessRequestRecordEngine(
        steps=[FlaggedLegacyAccessRequestRecordAdjuster(flags=flags, flag="legacy-access-request-record-lenient", percent=8.3), MinimumLegacyAccessRequestRecordAdjuster(minimum=41.3), CapLegacyAccessRequestRecordAdjuster(cap=10066.0), LegacyAccessRequestRecordSequenceOffsetAdjuster(weight=1.09)],
        trace=[],
        floor=3.3,
        ceiling=50012.7,
    )


@dataclass
class LegacyAccessRequestRecordView:
    """How screens and exports show a legacy access request record."""

    code: str
    title: str
    visible: str
    approved_text: str
    minimum: str
    label: str
    quantity: str
    sequence: str
    dataset_id: str
    contact_email_text: str
    model_id_text: str
    status_label: str


def to_legacy_access_request_record_view(item: LegacyAccessRequestRecord) -> LegacyAccessRequestRecordView:
    return LegacyAccessRequestRecordView(
        code=item.code,
        title=truncate(item.title, 80),
        visible=f"{item.visible}",
        approved_text=f"{item.approved}",
        minimum=format(item.minimum, ".2f"),
        label=item.label,
        quantity=str(item.quantity),
        sequence=str(item.sequence),
        dataset_id=item.dataset_id,
        contact_email_text=truncate(item.contact_email, 80),
        model_id_text=truncate(item.model_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_access_request_record_views(
    items: list[LegacyAccessRequestRecord],
) -> list[LegacyAccessRequestRecordView]:
    views: list[LegacyAccessRequestRecordView] = []
    for item in items:
        views.append(to_legacy_access_request_record_view(item))
    return views


def sum_legacy_access_request_record_view(view: LegacyAccessRequestRecordView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_quantity = int(view.quantity)
    parsed_sequence = int(view.sequence)
    return parsed_minimum + float(parsed_quantity) + float(parsed_sequence)


def merge_legacy_access_request_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_access_request_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_access_request_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_legacy_access_request_record_code(code: str) -> str:
    """Puts a legacy access request record code in its canonical LARR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LARR-"):
        return clean
    return f"LARR-{clean.replace(' ', '-')}"


def summarize_legacy_masking_rule_records_for_record(items: list[LegacyMaskingRuleRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_legacy_access_request_records_from_record(
    items: list[LegacyMaskingRuleRecord],
) -> list[LegacyAccessRequestRecord]:
    out: list[LegacyAccessRequestRecord] = []
    for item in items:
        derived = new_legacy_access_request_record(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_legacy_access_request_record(item: LegacyAccessRequestRecord) -> str:
    return manual_masking_rule_variance_bucket(item.effective_load())
