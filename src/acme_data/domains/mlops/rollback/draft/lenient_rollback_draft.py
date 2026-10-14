"""Lenient rollback drafts: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.forecast.training_run_forecast import training_run_forecast_bucket
from acme_data.domains.mlops.training_run.forecast.training_run_request import TrainingRunRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientRollbackDraftStatus(StrEnum):
    """Where a lenient rollback draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientRollbackDraft:
    """The record of a lenient rollback draft and its current status."""

    code: str
    label: str
    weight: float
    ends_at: int
    description: str
    discount: float
    watermark: int
    attempts: int
    rate: float
    column: str
    starts_at: int
    status: LenientRollbackDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRollbackDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientRollbackDraftStatus) -> bool:
        match self.status:
            case LenientRollbackDraftStatus.PROPOSED:
                return next_ == LenientRollbackDraftStatus.WITHDRAWN
            case LenientRollbackDraftStatus.APPROVED:
                match next_:
                    case LenientRollbackDraftStatus.REJECTED:
                        return True
                return False
            case LenientRollbackDraftStatus.REJECTED:
                match next_:
                    case LenientRollbackDraftStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientRollbackDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rollback draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'lenient rollback draft'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.watermark) - float(self.starts_at), 2)

    def copy(self) -> LenientRollbackDraft:
        return LenientRollbackDraft(
            code=self.code,
            label=self.label,
            weight=self.weight,
            ends_at=self.ends_at,
            description=self.description,
            discount=self.discount,
            watermark=self.watermark,
            attempts=self.attempts,
            rate=self.rate,
            column=self.column,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_rollback_draft(code: str, label: str) -> LenientRollbackDraft:
    """Starts a lenient rollback draft in status proposed."""
    return LenientRollbackDraft(
        code=code,
        label=label,
        weight=0.0,
        ends_at=0,
        description="",
        discount=0.0,
        watermark=0,
        attempts=0,
        rate=0.0,
        column="",
        starts_at=0,
        status=LenientRollbackDraftStatus.PROPOSED,
    )


class LenientRollbackDraftRule(Protocol):
    """A rule a lenient rollback draft must pass. Check returns its problems, or none."""

    def check(self, item: LenientRollbackDraft) -> list[str]: ...


@dataclass
class LenientRollbackDraftAllowedColumnRule:
    allowed: list[str]

    def check(self, item: LenientRollbackDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is stale"]
        return []


@dataclass
class LenientRollbackDraftDescriptionLengthRule:
    max_length: int

    def check(self, item: LenientRollbackDraft) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRollbackDraftWindowRule:
    max_span: int

    def check(self, item: LenientRollbackDraft) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class LenientRollbackDraftWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: LenientRollbackDraft) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRollbackDraftCodeLengthRule:
    max_length: int

    def check(self, item: LenientRollbackDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRollbackDraftWeightRangeRule:
    min: float
    max: float

    def check(self, item: LenientRollbackDraft) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRollbackDraftValidator:
    """Runs every rule of a lenient rollback draft."""

    rules: list[LenientRollbackDraftRule]

    def validate(self, item: LenientRollbackDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientRollbackDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRollbackDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rollback_draft_validator() -> LenientRollbackDraftValidator:
    return LenientRollbackDraftValidator(
        rules=[LenientRollbackDraftAllowedColumnRule(allowed=["pending", "primary", "primary"]), LenientRollbackDraftDescriptionLengthRule(max_length=32), LenientRollbackDraftWindowRule(max_span=120), LenientRollbackDraftWatermarkRangeRule(min=32, max=64), LenientRollbackDraftCodeLengthRule(max_length=32), LenientRollbackDraftWeightRangeRule(min=6.3, max=282.7)],
    )


class LenientRollbackDraftStore(Protocol):
    """Keeps lenient rollback drafts by code."""

    def find(self, code: str) -> LenientRollbackDraft | None: ...

    def save(self, item: LenientRollbackDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRollbackDraft]: ...


@dataclass
class MemoryLenientRollbackDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRollbackDraft]
    order: list[str]

    def find(self, code: str) -> LenientRollbackDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRollbackDraft) -> None:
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

    def list(self) -> list[LenientRollbackDraft]:
        out: list[LenientRollbackDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_rollback_draft_store() -> LenientRollbackDraftStore:
    return MemoryLenientRollbackDraftStore(items={}, order=[])


@dataclass
class CachedLenientRollbackDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRollbackDraftStore
    entries: dict[str, LenientRollbackDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRollbackDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRollbackDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRollbackDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRollbackDraft]:
        return self.inner.list()


def new_cached_lenient_rollback_draft_store(
    inner: MemoryLenientRollbackDraftStore,
    ttl: int,
    clock: Clock,
) -> LenientRollbackDraftStore:
    return CachedLenientRollbackDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRollbackDraftQuery:
    """Selects lenient rollback drafts. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRollbackDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRollbackDraft]) -> list[LenientRollbackDraft]:
        matched: list[LenientRollbackDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_rollback_drafts(
    store: LenientRollbackDraftStore,
    query: LenientRollbackDraftQuery,
) -> list[LenientRollbackDraft]:
    return query.apply(store.list())


@dataclass
class LenientRollbackDraftReport:
    """Totals of lenient rollback drafts by label."""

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


def build_lenient_rollback_draft_report(
    title: str,
    items: list[LenientRollbackDraft],
    clock: Clock,
) -> LenientRollbackDraftReport:
    groups: dict[str, list[LenientRollbackDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientRollbackDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return LenientRollbackDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientRollbackDraftCoordinator:
    """Moves lenient rollback drafts through their life cycle and keeps a journal of what it did."""

    store: LenientRollbackDraftStore
    validator: LenientRollbackDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rollback draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientRollbackDraftStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rollback draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientRollbackDraftStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_rollback_draft_coordinator(
    store: LenientRollbackDraftStore,
    clock: Clock,
) -> LenientRollbackDraftCoordinator:
    return LenientRollbackDraftCoordinator(
        store=store,
        validator=default_lenient_rollback_draft_validator(),
        clock=clock,
        journal=[],
    )


def lenient_rollback_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def lenient_rollback_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_training_run_requests_for_draft(items: list[TrainingRunRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_rollback_drafts_from_request(items: list[TrainingRunRequest]) -> list[LenientRollbackDraft]:
    out: list[LenientRollbackDraft] = []
    for item in items:
        derived = new_lenient_rollback_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_lenient_rollback_draft(item: LenientRollbackDraft) -> str:
    return training_run_forecast_bucket(item.weighted_load())
