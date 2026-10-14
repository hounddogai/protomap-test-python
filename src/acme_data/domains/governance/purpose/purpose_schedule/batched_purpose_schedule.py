"""Batched purpose schedules: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedPurposeScheduleStatus(StrEnum):
    """Where a batched purpose schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedPurposeSchedule:
    """A batched purpose schedule. Its code is unique within a tenant."""

    code: str
    label: str
    summary: str
    description: str
    revision: int
    sequence: int
    visible: bool
    status: BatchedPurposeScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPurposeScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedPurposeScheduleStatus) -> bool:
        match self.status:
            case BatchedPurposeScheduleStatus.REQUESTED:
                return next_ == BatchedPurposeScheduleStatus.REVOKED or next_ == BatchedPurposeScheduleStatus.EXPIRED
            case BatchedPurposeScheduleStatus.GRANTED:
                match next_:
                    case BatchedPurposeScheduleStatus.REVOKED | BatchedPurposeScheduleStatus.EXPIRED:
                        return True
                return False
            case BatchedPurposeScheduleStatus.REVOKED:
                match next_:
                    case BatchedPurposeScheduleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedPurposeScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched purpose schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.revision) + float(self.sequence), 2)

    def copy(self) -> BatchedPurposeSchedule:
        return BatchedPurposeSchedule(
            code=self.code,
            label=self.label,
            summary=self.summary,
            description=self.description,
            revision=self.revision,
            sequence=self.sequence,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_purpose_schedule(code: str, label: str) -> BatchedPurposeSchedule:
    """Starts a batched purpose schedule in status requested."""
    return BatchedPurposeSchedule(
        code=code,
        label=label,
        summary="",
        description="",
        revision=0,
        sequence=0,
        visible=False,
        status=BatchedPurposeScheduleStatus.REQUESTED,
    )


class BatchedPurposeScheduleRule(Protocol):
    """A rule a batched purpose schedule must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPurposeSchedule) -> list[str]: ...


@dataclass
class BatchedPurposeScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedPurposeSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class BatchedPurposeScheduleLabelLengthRule:
    max_length: int

    def check(self, item: BatchedPurposeSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPurposeScheduleRequiredDescriptionRule:
    message: str

    def check(self, item: BatchedPurposeSchedule) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPurposeScheduleDescriptionLengthRule:
    max_length: int

    def check(self, item: BatchedPurposeSchedule) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPurposeScheduleSequenceRangeRule:
    min: int
    max: int

    def check(self, item: BatchedPurposeSchedule) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedPurposeScheduleValidator:
    """Runs every rule of a batched purpose schedule."""

    rules: list[BatchedPurposeScheduleRule]

    def validate(self, item: BatchedPurposeSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedPurposeSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPurposeSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_purpose_schedule_validator() -> BatchedPurposeScheduleValidator:
    return BatchedPurposeScheduleValidator(
        rules=[BatchedPurposeScheduleAllowedCodeRule(allowed=[]), BatchedPurposeScheduleLabelLengthRule(max_length=80), BatchedPurposeScheduleRequiredDescriptionRule(message="batched purpose schedule needs this field"), BatchedPurposeScheduleDescriptionLengthRule(max_length=64), BatchedPurposeScheduleSequenceRangeRule(min=32, max=64)],
    )


class BatchedPurposeScheduleStore(Protocol):
    """Keeps batched purpose schedules by code."""

    def find(self, code: str) -> BatchedPurposeSchedule | None: ...

    def save(self, item: BatchedPurposeSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedPurposeSchedule]: ...


@dataclass
class MemoryBatchedPurposeScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedPurposeSchedule]
    order: list[str]

    def find(self, code: str) -> BatchedPurposeSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedPurposeSchedule) -> None:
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

    def list(self) -> list[BatchedPurposeSchedule]:
        out: list[BatchedPurposeSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_purpose_schedule_store() -> BatchedPurposeScheduleStore:
    return MemoryBatchedPurposeScheduleStore(items={}, order=[])


@dataclass
class CachedBatchedPurposeScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedPurposeScheduleStore
    entries: dict[str, BatchedPurposeSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedPurposeSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedPurposeSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedPurposeSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedPurposeSchedule]:
        return self.inner.list()


def new_cached_batched_purpose_schedule_store(
    inner: MemoryBatchedPurposeScheduleStore,
    ttl: int,
    clock: Clock,
) -> BatchedPurposeScheduleStore:
    return CachedBatchedPurposeScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedPurposeScheduleQuery:
    """Selects batched purpose schedules. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedPurposeSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedPurposeSchedule]) -> list[BatchedPurposeSchedule]:
        matched: list[BatchedPurposeSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_purpose_schedules(
    store: BatchedPurposeScheduleStore,
    query: BatchedPurposeScheduleQuery,
) -> list[BatchedPurposeSchedule]:
    return query.apply(store.list())


@dataclass
class BatchedPurposeScheduleReport:
    """Totals of batched purpose schedules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_batched_purpose_schedule_report(
    title: str,
    items: list[BatchedPurposeSchedule],
    clock: Clock,
) -> BatchedPurposeScheduleReport:
    groups: dict[str, list[BatchedPurposeSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedPurposeSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return BatchedPurposeScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedPurposeScheduleService:
    """Moves batched purpose schedules through their life cycle and keeps a journal of what it did."""

    store: BatchedPurposeScheduleStore
    validator: BatchedPurposeScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched purpose schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedPurposeScheduleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched purpose schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedPurposeScheduleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_batched_purpose_schedule_service(
    store: BatchedPurposeScheduleStore,
    clock: Clock,
) -> BatchedPurposeScheduleService:
    return BatchedPurposeScheduleService(
        store=store,
        validator=default_batched_purpose_schedule_validator(),
        clock=clock,
        journal=[],
    )


def normalize_batched_purpose_schedule_code(code: str) -> str:
    """Puts a batched purpose schedule code in its canonical BPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BPS-"):
        return clean
    return f"BPS-{clean.replace(' ', '-')}"


def merge_batched_purpose_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
