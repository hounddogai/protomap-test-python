"""Training run drafts: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.notice.shadow_allocation import ShadowAllocation
from acme_data.domains.mlops.shadow.notice.shadow_mapping import shadow_mapping_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TrainingRunDraftStatus(StrEnum):
    """Where a training run draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TrainingRunDraft:
    """One training run draft, with what the planners need to act on it."""

    code: str
    name: str
    checksum: str
    margin: float
    score: float
    grace_days: int
    priority: int
    currency: str
    owner_id: str
    duration_minutes: int
    status: TrainingRunDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunDraftStatus) -> bool:
        match self.status:
            case TrainingRunDraftStatus.NEW:
                return next_ == TrainingRunDraftStatus.QUEUED or next_ == TrainingRunDraftStatus.FAILED
            case TrainingRunDraftStatus.QUEUED:
                return next_ == TrainingRunDraftStatus.DONE or next_ == TrainingRunDraftStatus.FAILED
            case TrainingRunDraftStatus.RUNNING:
                match next_:
                    case TrainingRunDraftStatus.FAILED:
                        return True
                return False
            case TrainingRunDraftStatus.DONE:
                match next_:
                    case TrainingRunDraftStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.margin + float(self.grace_days), 2)

    def copy(self) -> TrainingRunDraft:
        return TrainingRunDraft(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            margin=self.margin,
            score=self.score,
            grace_days=self.grace_days,
            priority=self.priority,
            currency=self.currency,
            owner_id=self.owner_id,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_draft(code: str, name: str) -> TrainingRunDraft:
    """Starts a training run draft in status new."""
    return TrainingRunDraft(
        code=code,
        name=name,
        checksum="",
        margin=0.0,
        score=0.0,
        grace_days=0,
        priority=0,
        currency="",
        owner_id="",
        duration_minutes=0,
        status=TrainingRunDraftStatus.NEW,
    )


class TrainingRunDraftRule(Protocol):
    """A rule a training run draft must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunDraft) -> list[str]: ...


@dataclass
class TrainingRunDraftCurrencyLengthRule:
    max_length: int

    def check(self, item: TrainingRunDraft) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunDraftChecksumLengthRule:
    max_length: int

    def check(self, item: TrainingRunDraft) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunDraftRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunDraftRequiredCurrencyRule:
    message: str

    def check(self, item: TrainingRunDraft) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunDraftValidator:
    """Runs every rule of a training run draft."""

    rules: list[TrainingRunDraftRule]

    def validate(self, item: TrainingRunDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_draft_validator() -> TrainingRunDraftValidator:
    return TrainingRunDraftValidator(
        rules=[TrainingRunDraftCurrencyLengthRule(max_length=120), TrainingRunDraftChecksumLengthRule(max_length=120), TrainingRunDraftRequiredCodeRule(message="training run draft needs a value"), TrainingRunDraftRequiredCurrencyRule(message="training run draft needs an entry")],
    )


class TrainingRunDraftStore(Protocol):
    """Keeps training run drafts by code."""

    def find(self, code: str) -> TrainingRunDraft | None: ...

    def save(self, item: TrainingRunDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunDraft]: ...


@dataclass
class MemoryTrainingRunDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunDraft]
    order: list[str]

    def find(self, code: str) -> TrainingRunDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunDraft) -> None:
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

    def list(self) -> list[TrainingRunDraft]:
        out: list[TrainingRunDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_draft_store() -> TrainingRunDraftStore:
    return MemoryTrainingRunDraftStore(items={}, order=[])


@dataclass
class CachedTrainingRunDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunDraftStore
    entries: dict[str, TrainingRunDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunDraft]:
        return self.inner.list()


def new_cached_training_run_draft_store(
    inner: MemoryTrainingRunDraftStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunDraftStore:
    return CachedTrainingRunDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunDraftQuery:
    """Selects training run drafts. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunDraft]) -> list[TrainingRunDraft]:
        matched: list[TrainingRunDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_drafts(store: TrainingRunDraftStore, query: TrainingRunDraftQuery) -> list[TrainingRunDraft]:
    return query.apply(store.list())


@dataclass
class TrainingRunDraftDesk:
    """Moves training run drafts through their life cycle and keeps a journal of what it did."""

    store: TrainingRunDraftStore
    validator: TrainingRunDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_training_run_draft_desk(store: TrainingRunDraftStore, clock: Clock) -> TrainingRunDraftDesk:
    return TrainingRunDraftDesk(
        store=store,
        validator=default_training_run_draft_validator(),
        clock=clock,
        journal=[],
    )


def training_run_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def training_run_draft_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_shadow_allocations_for_draft(items: list[ShadowAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_training_run_drafts_from_allocation(items: list[ShadowAllocation]) -> list[TrainingRunDraft]:
    out: list[TrainingRunDraft] = []
    for item in items:
        derived = new_training_run_draft(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_training_run_draft(item: TrainingRunDraft) -> float:
    return shadow_mapping_weight(4, True)
