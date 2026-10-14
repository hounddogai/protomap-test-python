"""Batched tag policy records: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.digest.manual_glossary_term_slot import (
    manual_glossary_term_slot_weight,
)
from acme_data.domains.catalogops.glossary_term.digest.scheduled_glossary_term_digest import (
    ScheduledGlossaryTermDigest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedTagPolicyRecordStatus(StrEnum):
    """Where a batched tag policy record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedTagPolicyRecord:
    """One batched tag policy record, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    sequence: int
    visible: bool
    amount: float
    weight: float
    owner_team: str
    budget: float
    starts_at: int
    status: BatchedTagPolicyRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTagPolicyRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedTagPolicyRecordStatus) -> bool:
        match self.status:
            case BatchedTagPolicyRecordStatus.CREATED:
                match next_:
                    case BatchedTagPolicyRecordStatus.VALIDATED | BatchedTagPolicyRecordStatus.RETIRED:
                        return True
                return False
            case BatchedTagPolicyRecordStatus.VALIDATED:
                return next_ == BatchedTagPolicyRecordStatus.PUBLISHED or next_ == BatchedTagPolicyRecordStatus.RETIRED
            case BatchedTagPolicyRecordStatus.PUBLISHED:
                return next_ == BatchedTagPolicyRecordStatus.RETIRED
        return False

    def move_to(self, next_: BatchedTagPolicyRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched tag policy record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'batched tag policy record'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.starts_at) - self.budget, 2)

    def copy(self) -> BatchedTagPolicyRecord:
        return BatchedTagPolicyRecord(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            sequence=self.sequence,
            visible=self.visible,
            amount=self.amount,
            weight=self.weight,
            owner_team=self.owner_team,
            budget=self.budget,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_tag_policy_record(code: str, name: str) -> BatchedTagPolicyRecord:
    """Starts a batched tag policy record in status created."""
    return BatchedTagPolicyRecord(
        code=code,
        name=name,
        window_days=0,
        sequence=0,
        visible=False,
        amount=0.0,
        weight=0.0,
        owner_team="",
        budget=0.0,
        starts_at=0,
        status=BatchedTagPolicyRecordStatus.CREATED,
    )


class BatchedTagPolicyRecordRule(Protocol):
    """A rule a batched tag policy record must pass. Check returns its problems, or none."""

    def check(self, item: BatchedTagPolicyRecord) -> list[str]: ...


@dataclass
class BatchedTagPolicyRecordAmountRangeRule:
    min: float
    max: float

    def check(self, item: BatchedTagPolicyRecord) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedTagPolicyRecordSequenceRangeRule:
    min: int
    max: int

    def check(self, item: BatchedTagPolicyRecord) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class BatchedTagPolicyRecordRequiredNameRule:
    message: str

    def check(self, item: BatchedTagPolicyRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTagPolicyRecordNameLengthRule:
    max_length: int

    def check(self, item: BatchedTagPolicyRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedTagPolicyRecordCodeLengthRule:
    max_length: int

    def check(self, item: BatchedTagPolicyRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedTagPolicyRecordValidator:
    """Runs every rule of a batched tag policy record."""

    rules: list[BatchedTagPolicyRecordRule]

    def validate(self, item: BatchedTagPolicyRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedTagPolicyRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedTagPolicyRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_tag_policy_record_validator() -> BatchedTagPolicyRecordValidator:
    return BatchedTagPolicyRecordValidator(
        rules=[BatchedTagPolicyRecordAmountRangeRule(min=4.1, max=1673.0), BatchedTagPolicyRecordSequenceRangeRule(min=255, max=255), BatchedTagPolicyRecordRequiredNameRule(message="batched tag policy record needs this field"), BatchedTagPolicyRecordNameLengthRule(max_length=86400), BatchedTagPolicyRecordCodeLengthRule(max_length=120)],
    )


class BatchedTagPolicyRecordStore(Protocol):
    """Keeps batched tag policy records by code."""

    def find(self, code: str) -> BatchedTagPolicyRecord | None: ...

    def save(self, item: BatchedTagPolicyRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedTagPolicyRecord]: ...


@dataclass
class MemoryBatchedTagPolicyRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedTagPolicyRecord]
    order: list[str]

    def find(self, code: str) -> BatchedTagPolicyRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedTagPolicyRecord) -> None:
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

    def list(self) -> list[BatchedTagPolicyRecord]:
        out: list[BatchedTagPolicyRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_tag_policy_record_store() -> BatchedTagPolicyRecordStore:
    return MemoryBatchedTagPolicyRecordStore(items={}, order=[])


@dataclass
class CachedBatchedTagPolicyRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedTagPolicyRecordStore
    entries: dict[str, BatchedTagPolicyRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedTagPolicyRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedTagPolicyRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedTagPolicyRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedTagPolicyRecord]:
        return self.inner.list()


def new_cached_batched_tag_policy_record_store(
    inner: MemoryBatchedTagPolicyRecordStore,
    ttl: int,
    clock: Clock,
) -> BatchedTagPolicyRecordStore:
    return CachedBatchedTagPolicyRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedTagPolicyRecordQuery:
    """Selects batched tag policy records. Empty fields match all."""

    owner_team: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedTagPolicyRecord) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedTagPolicyRecord]) -> list[BatchedTagPolicyRecord]:
        matched: list[BatchedTagPolicyRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_tag_policy_records(
    store: BatchedTagPolicyRecordStore,
    query: BatchedTagPolicyRecordQuery,
) -> list[BatchedTagPolicyRecord]:
    return query.apply(store.list())


class BatchedTagPolicyRecordModifier(Protocol):
    """One step of the batched tag policy record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedTagPolicyRecord, value: float) -> float: ...


@dataclass
class RoundingBatchedTagPolicyRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedTagPolicyRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamBatchedTagPolicyRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: BatchedTagPolicyRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedTagPolicyRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedTagPolicyRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumBatchedTagPolicyRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedTagPolicyRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedBatchedTagPolicyRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedTagPolicyRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedTagPolicyRecordWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: BatchedTagPolicyRecord, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class BatchedTagPolicyRecordEngine:
    """Runs the batched tag policy record steps in order and keeps a trace of each."""

    steps: list[BatchedTagPolicyRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedTagPolicyRecord) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedTagPolicyRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_tag_policy_record_engine(flags: Registry) -> BatchedTagPolicyRecordEngine:
    return BatchedTagPolicyRecordEngine(
        steps=[RoundingBatchedTagPolicyRecordAdjuster(step=1.0), OwnerTeamBatchedTagPolicyRecordAdjuster(factors={"online": 0.72}), CapBatchedTagPolicyRecordAdjuster(cap=46913.0), MinimumBatchedTagPolicyRecordAdjuster(minimum=24.3), FlaggedBatchedTagPolicyRecordAdjuster(flags=flags, flag="batched-tag-policy-record-regional", percent=-1.1), BatchedTagPolicyRecordWeightOffsetAdjuster(weight=1.87)],
        trace=[],
        floor=0.7,
        ceiling=2655.0,
    )


@dataclass
class BatchedTagPolicyRecordView:
    """How screens and exports show a batched tag policy record."""

    code: str
    name_text: str
    window_days: str
    sequence_text: str
    visible: str
    amount: str
    weight_text: str
    owner_team_text: str
    budget_text: str
    starts_at: str
    status_label: str


def to_batched_tag_policy_record_view(item: BatchedTagPolicyRecord) -> BatchedTagPolicyRecordView:
    return BatchedTagPolicyRecordView(
        code=item.code,
        name_text=item.name,
        window_days=str(item.window_days),
        sequence_text=str(item.sequence),
        visible=f"{item.visible}",
        amount=format(item.amount, ".2f"),
        weight_text=format(item.weight, ".2f"),
        owner_team_text=item.owner_team,
        budget_text=format(item.budget, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_tag_policy_record_views(items: list[BatchedTagPolicyRecord]) -> list[BatchedTagPolicyRecordView]:
    views: list[BatchedTagPolicyRecordView] = []
    for item in items:
        views.append(to_batched_tag_policy_record_view(item))
    return views


def sum_batched_tag_policy_record_view(view: BatchedTagPolicyRecordView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_sequence = int(view.sequence_text)
    parsed_amount = float(view.amount)
    return float(parsed_window_days) + float(parsed_sequence) + parsed_amount


def normalize_batched_tag_policy_record_code(code: str) -> str:
    """Puts a batched tag policy record code in its canonical BTPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BTPR-"):
        return clean
    return f"BTPR-{clean.replace(' ', '-')}"


def classify_batched_tag_policy_record(score: float) -> str:
    """Names the band a batched tag policy record score falls in."""
    if score < 24.3:
        return "critical"
    if score < 35.7:
        return "elevated"
    if score < 51.7:
        return "watch"
    if score < 90.1:
        return "minimal"
    return "high"


def batched_tag_policy_record_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_scheduled_glossary_term_digests_for_record(
    items: list[ScheduledGlossaryTermDigest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_batched_tag_policy_records_from_digest(
    items: list[ScheduledGlossaryTermDigest],
) -> list[BatchedTagPolicyRecord]:
    out: list[BatchedTagPolicyRecord] = []
    for item in items:
        derived = new_batched_tag_policy_record(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_batched_tag_policy_record(item: BatchedTagPolicyRecord) -> float:
    return manual_glossary_term_slot_weight(5, True)
