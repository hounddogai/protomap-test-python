"""Batched retention entries: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.policy.legacy_purpose_profile import LegacyPurposeProfile
from acme_data.domains.governance.purpose.policy.tiered_purpose_review import classify_tiered_purpose_review
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class BatchedRetentionEntryStatus(StrEnum):
    """Where a batched retention entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedRetentionEntry:
    """A batched retention entry. Its code is unique within a tenant."""

    code: str
    title: str
    attributes: dict[str, str]
    threshold: float
    region: str
    dataset_id: str
    feature_name: str
    partition: str
    sample_rate: float
    locale: str
    status: BatchedRetentionEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRetentionEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedRetentionEntryStatus) -> bool:
        match self.status:
            case BatchedRetentionEntryStatus.DRAFT:
                return next_ == BatchedRetentionEntryStatus.PENDING
            case BatchedRetentionEntryStatus.PENDING:
                match next_:
                    case BatchedRetentionEntryStatus.ACTIVE | BatchedRetentionEntryStatus.CLOSED:
                        return True
                return False
            case BatchedRetentionEntryStatus.ACTIVE:
                return next_ == BatchedRetentionEntryStatus.SUSPENDED or next_ == BatchedRetentionEntryStatus.CLOSED
            case BatchedRetentionEntryStatus.SUSPENDED:
                return next_ == BatchedRetentionEntryStatus.CLOSED
        return False

    def move_to(self, next_: BatchedRetentionEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched retention entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(self.sample_rate + self.threshold, 2)

    def copy(self) -> BatchedRetentionEntry:
        return BatchedRetentionEntry(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            threshold=self.threshold,
            region=self.region,
            dataset_id=self.dataset_id,
            feature_name=self.feature_name,
            partition=self.partition,
            sample_rate=self.sample_rate,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_retention_entry(code: str, title: str) -> BatchedRetentionEntry:
    """Starts a batched retention entry in status draft."""
    return BatchedRetentionEntry(
        code=code,
        title=title,
        attributes={},
        threshold=0.0,
        region="",
        dataset_id="",
        feature_name="",
        partition="",
        sample_rate=0.0,
        locale="",
        status=BatchedRetentionEntryStatus.DRAFT,
    )


class BatchedRetentionEntryRule(Protocol):
    """A rule a batched retention entry must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRetentionEntry) -> list[str]: ...


@dataclass
class BatchedRetentionEntryCodePrefixRule:
    prefix: str

    def check(self, item: BatchedRetentionEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedRetentionEntryAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: BatchedRetentionEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is duplicated"]
        return []


@dataclass
class BatchedRetentionEntryRequiredRegionRule:
    message: str

    def check(self, item: BatchedRetentionEntry) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionEntryThresholdRangeRule:
    min: float
    max: float

    def check(self, item: BatchedRetentionEntry) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class BatchedRetentionEntryRequiredDatasetIdRule:
    message: str

    def check(self, item: BatchedRetentionEntry) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionEntryRegionLengthRule:
    max_length: int

    def check(self, item: BatchedRetentionEntry) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRetentionEntryValidator:
    """Runs every rule of a batched retention entry."""

    rules: list[BatchedRetentionEntryRule]

    def validate(self, item: BatchedRetentionEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedRetentionEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRetentionEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_retention_entry_validator() -> BatchedRetentionEntryValidator:
    return BatchedRetentionEntryValidator(
        rules=[BatchedRetentionEntryCodePrefixRule(prefix="OPS"), BatchedRetentionEntryAllowedPartitionRule(allowed=[]), BatchedRetentionEntryRequiredRegionRule(message="batched retention entry needs a value"), BatchedRetentionEntryThresholdRangeRule(min=2.4, max=4249.6), BatchedRetentionEntryRequiredDatasetIdRule(message="batched retention entry needs this field"), BatchedRetentionEntryRegionLengthRule(max_length=120)],
    )


class BatchedRetentionEntryStore(Protocol):
    """Keeps batched retention entries by code."""

    def find(self, code: str) -> BatchedRetentionEntry | None: ...

    def save(self, item: BatchedRetentionEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRetentionEntry]: ...


@dataclass
class MemoryBatchedRetentionEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRetentionEntry]
    order: list[str]

    def find(self, code: str) -> BatchedRetentionEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRetentionEntry) -> None:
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

    def list(self) -> list[BatchedRetentionEntry]:
        out: list[BatchedRetentionEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_retention_entry_store() -> BatchedRetentionEntryStore:
    return MemoryBatchedRetentionEntryStore(items={}, order=[])


@dataclass
class CachedBatchedRetentionEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRetentionEntryStore
    entries: dict[str, BatchedRetentionEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRetentionEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRetentionEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRetentionEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRetentionEntry]:
        return self.inner.list()


def new_cached_batched_retention_entry_store(
    inner: MemoryBatchedRetentionEntryStore,
    ttl: int,
    clock: Clock,
) -> BatchedRetentionEntryStore:
    return CachedBatchedRetentionEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRetentionEntryQuery:
    """Selects batched retention entries. Empty fields match all."""

    region: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRetentionEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRetentionEntry]) -> list[BatchedRetentionEntry]:
        matched: list[BatchedRetentionEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_retention_entries(
    store: BatchedRetentionEntryStore,
    query: BatchedRetentionEntryQuery,
) -> list[BatchedRetentionEntry]:
    return query.apply(store.list())


class BatchedRetentionEntryStep(Protocol):
    """One step of the batched retention entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRetentionEntry, value: float) -> float: ...


@dataclass
class PercentBatchedRetentionEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedRetentionEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedRetentionEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedRetentionEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedRetentionEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedRetentionEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedRetentionEntryEngine:
    """Runs the batched retention entry steps in order and keeps a trace of each."""

    steps: list[BatchedRetentionEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedRetentionEntry) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedRetentionEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_retention_entry_engine() -> BatchedRetentionEntryEngine:
    return BatchedRetentionEntryEngine(
        steps=[PercentBatchedRetentionEntryAdjuster(percent=-2.0), CapBatchedRetentionEntryAdjuster(cap=16422.0), RoundingBatchedRetentionEntryAdjuster(step=0.05)],
        trace=[],
        floor=2.5,
        ceiling=67623.3,
    )


@dataclass
class BatchedRetentionEntryView:
    """How screens and exports show a batched retention entry."""

    code: str
    title_text: str
    threshold_text: str
    region: str
    dataset_id: str
    feature_name: str
    partition: str
    sample_rate: str
    locale: str
    status_label: str


def to_batched_retention_entry_view(item: BatchedRetentionEntry) -> BatchedRetentionEntryView:
    return BatchedRetentionEntryView(
        code=truncate(item.code, 80),
        title_text=item.title,
        threshold_text=format(item.threshold, ".2f"),
        region=item.region,
        dataset_id=truncate(item.dataset_id, 40),
        feature_name=item.feature_name,
        partition=item.partition,
        sample_rate=format(item.sample_rate, ".2f"),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_batched_retention_entry_views(items: list[BatchedRetentionEntry]) -> list[BatchedRetentionEntryView]:
    views: list[BatchedRetentionEntryView] = []
    for item in items:
        views.append(to_batched_retention_entry_view(item))
    return views


def sum_batched_retention_entry_view(view: BatchedRetentionEntryView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_threshold + parsed_sample_rate


@dataclass
class BatchedRetentionEntryDesk:
    """Moves batched retention entries through their life cycle and keeps a journal of what it did."""

    store: BatchedRetentionEntryStore
    validator: BatchedRetentionEntryValidator
    clock: Clock
    journal: list[str]
    engine: BatchedRetentionEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedRetentionEntryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedRetentionEntryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention entry {code} not found")
        result = self.engine.compute(item)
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


def new_batched_retention_entry_desk(store: BatchedRetentionEntryStore, clock: Clock) -> BatchedRetentionEntryDesk:
    return BatchedRetentionEntryDesk(
        store=store,
        validator=default_batched_retention_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_retention_entry_engine(),
    )


def batched_retention_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def batched_retention_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53450.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53450.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_batched_retention_entry_code(code: str) -> str:
    """Puts a batched retention entry code in its canonical BRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BRE-"):
        return clean
    return f"BRE-{clean.replace(' ', '-')}"


def merge_batched_retention_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_purpose_profiles_for_entry(items: list[LegacyPurposeProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_batched_retention_entries_from_profile(items: list[LegacyPurposeProfile]) -> list[BatchedRetentionEntry]:
    out: list[BatchedRetentionEntry] = []
    for item in items:
        derived = new_batched_retention_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_batched_retention_entry(item: BatchedRetentionEntry) -> str:
    return classify_tiered_purpose_review(item.projected_load())
