"""Batched exposure drafts: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.allocation.global_experiment_group import (
    GlobalExperimentGroup,
    global_experiment_group_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedExposureDraftStatus(StrEnum):
    """Where a batched exposure draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedExposureDraft:
    """A batched exposure draft as the exposure team keeps it."""

    code: str
    label: str
    dataset_id: str
    source: str
    quantity: int
    sequence: int
    country: str
    drift: float
    status: BatchedExposureDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExposureDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedExposureDraftStatus) -> bool:
        match self.status:
            case BatchedExposureDraftStatus.IDLE:
                return next_ == BatchedExposureDraftStatus.DRAINING
            case BatchedExposureDraftStatus.WARMING:
                match next_:
                    case BatchedExposureDraftStatus.READY:
                        return True
                return False
            case BatchedExposureDraftStatus.READY:
                return next_ == BatchedExposureDraftStatus.DRAINING
            case BatchedExposureDraftStatus.DRAINING:
                return next_ == BatchedExposureDraftStatus.STOPPED
        return False

    def move_to(self, next_: BatchedExposureDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched exposure draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(self.drift + float(self.quantity), 2)

    def copy(self) -> BatchedExposureDraft:
        return BatchedExposureDraft(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            source=self.source,
            quantity=self.quantity,
            sequence=self.sequence,
            country=self.country,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_exposure_draft(code: str, label: str) -> BatchedExposureDraft:
    """Starts a batched exposure draft in status idle."""
    return BatchedExposureDraft(
        code=code,
        label=label,
        dataset_id="",
        source="",
        quantity=0,
        sequence=0,
        country="",
        drift=0.0,
        status=BatchedExposureDraftStatus.IDLE,
    )


class BatchedExposureDraftRule(Protocol):
    """A rule a batched exposure draft must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExposureDraft) -> list[str]: ...


@dataclass
class BatchedExposureDraftQuantityRangeRule:
    min: int
    max: int

    def check(self, item: BatchedExposureDraft) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedExposureDraftCodeLengthRule:
    max_length: int

    def check(self, item: BatchedExposureDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExposureDraftSequenceRangeRule:
    min: int
    max: int

    def check(self, item: BatchedExposureDraft) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedExposureDraftValidator:
    """Runs every rule of a batched exposure draft."""

    rules: list[BatchedExposureDraftRule]

    def validate(self, item: BatchedExposureDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedExposureDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExposureDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_exposure_draft_validator() -> BatchedExposureDraftValidator:
    return BatchedExposureDraftValidator(
        rules=[BatchedExposureDraftQuantityRangeRule(min=120, max=1000), BatchedExposureDraftCodeLengthRule(max_length=1000), BatchedExposureDraftSequenceRangeRule(min=120, max=3600)],
    )


class BatchedExposureDraftStore(Protocol):
    """Keeps batched exposure drafts by code."""

    def find(self, code: str) -> BatchedExposureDraft | None: ...

    def save(self, item: BatchedExposureDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExposureDraft]: ...


@dataclass
class MemoryBatchedExposureDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExposureDraft]
    order: list[str]

    def find(self, code: str) -> BatchedExposureDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExposureDraft) -> None:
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

    def list(self) -> list[BatchedExposureDraft]:
        out: list[BatchedExposureDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_exposure_draft_store() -> BatchedExposureDraftStore:
    return MemoryBatchedExposureDraftStore(items={}, order=[])


@dataclass
class CachedBatchedExposureDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExposureDraftStore
    entries: dict[str, BatchedExposureDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExposureDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExposureDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExposureDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExposureDraft]:
        return self.inner.list()


def new_cached_batched_exposure_draft_store(
    inner: MemoryBatchedExposureDraftStore,
    ttl: int,
    clock: Clock,
) -> BatchedExposureDraftStore:
    return CachedBatchedExposureDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExposureDraftQuery:
    """Selects batched exposure drafts. Empty fields match all."""

    source: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExposureDraft) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExposureDraft]) -> list[BatchedExposureDraft]:
        matched: list[BatchedExposureDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_exposure_drafts(
    store: BatchedExposureDraftStore,
    query: BatchedExposureDraftQuery,
) -> list[BatchedExposureDraft]:
    return query.apply(store.list())


class BatchedExposureDraftAdjuster(Protocol):
    """One step of the batched exposure draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExposureDraft, value: float) -> float: ...


@dataclass
class CapBatchedExposureDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedExposureDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedExposureDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedExposureDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBatchedExposureDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedExposureDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedExposureDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedExposureDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedExposureDraftEngine:
    """Runs the batched exposure draft steps in order and keeps a trace of each."""

    steps: list[BatchedExposureDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedExposureDraft) -> float:
        current = item.projected_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedExposureDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_exposure_draft_engine() -> BatchedExposureDraftEngine:
    return BatchedExposureDraftEngine(
        steps=[CapBatchedExposureDraftAdjuster(cap=29882.0), RoundingBatchedExposureDraftAdjuster(step=0.5), PercentBatchedExposureDraftAdjuster(percent=-19.3), MinimumBatchedExposureDraftAdjuster(minimum=3.4)],
        trace=[],
        floor=1.5,
        ceiling=90606.8,
    )


@dataclass
class BatchedExposureDraftView:
    """How screens and exports show a batched exposure draft."""

    code_text: str
    label: str
    dataset_id: str
    source: str
    quantity: str
    sequence_text: str
    country: str
    drift_text: str
    status_label: str


def to_batched_exposure_draft_view(item: BatchedExposureDraft) -> BatchedExposureDraftView:
    return BatchedExposureDraftView(
        code_text=item.code,
        label=item.label,
        dataset_id=item.dataset_id,
        source=item.source,
        quantity=str(item.quantity),
        sequence_text=str(item.sequence),
        country=item.country,
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_exposure_draft_views(items: list[BatchedExposureDraft]) -> list[BatchedExposureDraftView]:
    views: list[BatchedExposureDraftView] = []
    for item in items:
        views.append(to_batched_exposure_draft_view(item))
    return views


def sum_batched_exposure_draft_view(view: BatchedExposureDraftView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_sequence = int(view.sequence_text)
    parsed_drift = float(view.drift_text)
    return float(parsed_quantity) + float(parsed_sequence) + parsed_drift


@dataclass
class BatchedExposureDraftReport:
    """Totals of batched exposure drafts by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_batched_exposure_draft_report(
    title: str,
    items: list[BatchedExposureDraft],
    clock: Clock,
) -> BatchedExposureDraftReport:
    groups: dict[str, list[BatchedExposureDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedExposureDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return BatchedExposureDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedExposureDraftCoordinator:
    """Moves batched exposure drafts through their life cycle and keeps a journal of what it did."""

    store: BatchedExposureDraftStore
    validator: BatchedExposureDraftValidator
    clock: Clock
    journal: list[str]
    engine: BatchedExposureDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched exposure draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedExposureDraftStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched exposure draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedExposureDraftStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched exposure draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_batched_exposure_draft_coordinator(
    store: BatchedExposureDraftStore,
    clock: Clock,
) -> BatchedExposureDraftCoordinator:
    return BatchedExposureDraftCoordinator(
        store=store,
        validator=default_batched_exposure_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_exposure_draft_engine(),
    )


def probe_batched_exposure_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-exposure-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_exposure_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_global_experiment_groups_for_draft(items: list[GlobalExperimentGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_batched_exposure_drafts_from_group(items: list[GlobalExperimentGroup]) -> list[BatchedExposureDraft]:
    out: list[BatchedExposureDraft] = []
    for item in items:
        derived = new_batched_exposure_draft(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def merge_batched_exposure_draft(item: BatchedExposureDraft) -> str:
    return global_experiment_group_bucket(item.projected_total())
