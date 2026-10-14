"""Shadow batches: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.window.batched_evaluation_window import (
    BatchedEvaluationWindow,
    batched_evaluation_window_weight,
)
from acme_data.domains.mlops.rollback.rollback_variance.regional_rollback_rule import RegionalRollbackRule
from acme_data.domains.mlops.rollback.rollback_variance.rollback_record import rollback_record_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ShadowBatchStatus(StrEnum):
    """Where a shadow batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ShadowBatch:
    """A shadow batch. Its code is unique within a tenant."""

    code: str
    label: str
    margin: float
    retries: int
    bytes_scanned: int
    budget: float
    quantity: int
    visible: bool
    status: ShadowBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ShadowBatchStatus) -> bool:
        match self.status:
            case ShadowBatchStatus.IDLE:
                match next_:
                    case ShadowBatchStatus.DRAINING | ShadowBatchStatus.STOPPED:
                        return True
                return False
            case ShadowBatchStatus.WARMING:
                match next_:
                    case ShadowBatchStatus.READY | ShadowBatchStatus.STOPPED:
                        return True
                return False
            case ShadowBatchStatus.READY:
                match next_:
                    case ShadowBatchStatus.DRAINING:
                        return True
                return False
            case ShadowBatchStatus.DRAINING:
                return next_ == ShadowBatchStatus.STOPPED
        return False

    def move_to(self, next_: ShadowBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(float(self.bytes_scanned) - float(self.quantity), 2)

    def copy(self) -> ShadowBatch:
        return ShadowBatch(
            code=self.code,
            label=self.label,
            margin=self.margin,
            retries=self.retries,
            bytes_scanned=self.bytes_scanned,
            budget=self.budget,
            quantity=self.quantity,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_shadow_batch(code: str, label: str) -> ShadowBatch:
    """Starts a shadow batch in status idle."""
    return ShadowBatch(
        code=code,
        label=label,
        margin=0.0,
        retries=0,
        bytes_scanned=0,
        budget=0.0,
        quantity=0,
        visible=False,
        status=ShadowBatchStatus.IDLE,
    )


class ShadowBatchRule(Protocol):
    """A rule a shadow batch must pass. Check returns its problems, or none."""

    def check(self, item: ShadowBatch) -> list[str]: ...


@dataclass
class ShadowBatchVisibleGuardRule:
    limit: float

    def check(self, item: ShadowBatch) -> list[str]:
        if item.visible and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while visible"]
        return []


@dataclass
class ShadowBatchCodePrefixRule:
    prefix: str

    def check(self, item: ShadowBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowBatchRequiredCodeRule:
    message: str

    def check(self, item: ShadowBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowBatchValidator:
    """Runs every rule of a shadow batch."""

    rules: list[ShadowBatchRule]

    def validate(self, item: ShadowBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_batch_validator() -> ShadowBatchValidator:
    return ShadowBatchValidator(
        rules=[ShadowBatchVisibleGuardRule(limit=5.7), ShadowBatchCodePrefixRule(prefix="OPS"), ShadowBatchRequiredCodeRule(message="shadow batch needs a value")],
    )


class ShadowBatchStore(Protocol):
    """Keeps shadow batches by code."""

    def find(self, code: str) -> ShadowBatch | None: ...

    def save(self, item: ShadowBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowBatch]: ...


@dataclass
class MemoryShadowBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowBatch]
    order: list[str]

    def find(self, code: str) -> ShadowBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowBatch) -> None:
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

    def list(self) -> list[ShadowBatch]:
        out: list[ShadowBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_batch_store() -> ShadowBatchStore:
    return MemoryShadowBatchStore(items={}, order=[])


@dataclass
class CachedShadowBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowBatchStore
    entries: dict[str, ShadowBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowBatch]:
        return self.inner.list()


def new_cached_shadow_batch_store(inner: MemoryShadowBatchStore, ttl: int, clock: Clock) -> ShadowBatchStore:
    return CachedShadowBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowBatchQuery:
    """Selects shadow batches. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowBatch]) -> list[ShadowBatch]:
        matched: list[ShadowBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_batches(store: ShadowBatchStore, query: ShadowBatchQuery) -> list[ShadowBatch]:
    return query.apply(store.list())


@dataclass
class ShadowBatchReport:
    """Totals of shadow batches by label."""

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


def build_shadow_batch_report(title: str, items: list[ShadowBatch], clock: Clock) -> ShadowBatchReport:
    groups: dict[str, list[ShadowBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ShadowBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return ShadowBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ShadowBatchManager:
    """Moves shadow batches through their life cycle and keeps a journal of what it did."""

    store: ShadowBatchStore
    validator: ShadowBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowBatchStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowBatchStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_shadow_batch_manager(store: ShadowBatchStore, clock: Clock) -> ShadowBatchManager:
    return ShadowBatchManager(store=store, validator=default_shadow_batch_validator(), clock=clock, journal=[])


def merge_shadow_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12893.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12893.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_shadow_batch_code(code: str) -> str:
    """Puts a shadow batch code in its canonical SB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SB-"):
        return clean
    return f"SB-{clean.replace(' ', '-')}"


def shadow_batch_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_batched_evaluation_windows_for_batch(items: list[BatchedEvaluationWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_shadow_batches_from_window(items: list[BatchedEvaluationWindow]) -> list[ShadowBatch]:
    out: list[ShadowBatch] = []
    for item in items:
        derived = new_shadow_batch(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_shadow_batch(item: ShadowBatch) -> float:
    return batched_evaluation_window_weight(5, True)


def summarize_regional_rollback_rules_for_batch(items: list[RegionalRollbackRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_shadow_batches_from_rule(items: list[RegionalRollbackRule]) -> list[ShadowBatch]:
    out: list[ShadowBatch] = []
    for item in items:
        derived = new_shadow_batch(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_shadow_batch(item: ShadowBatch) -> str:
    return rollback_record_bucket(item.adjusted_value())
