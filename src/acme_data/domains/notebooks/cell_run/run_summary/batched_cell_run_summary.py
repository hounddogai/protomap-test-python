"""Batched cell run summaries: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.snapshot_milestone.adaptive_snapshot_claim import (
    AdaptiveSnapshotClaim,
    normalize_adaptive_snapshot_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedCellRunSummaryStatus(StrEnum):
    """Where a batched cell run summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedCellRunSummary:
    """The record of a batched cell run summary and its current status."""

    code: str
    name: str
    summary: str
    job_id: str
    weight: float
    score: float
    retries: int
    capacity: int
    floor_value: float
    status: BatchedCellRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCellRunSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedCellRunSummaryStatus) -> bool:
        match self.status:
            case BatchedCellRunSummaryStatus.CREATED:
                return next_ == BatchedCellRunSummaryStatus.VALIDATED or next_ == BatchedCellRunSummaryStatus.RETIRED
            case BatchedCellRunSummaryStatus.VALIDATED:
                return next_ == BatchedCellRunSummaryStatus.PUBLISHED or next_ == BatchedCellRunSummaryStatus.RETIRED
            case BatchedCellRunSummaryStatus.PUBLISHED:
                return next_ == BatchedCellRunSummaryStatus.RETIRED
        return False

    def move_to(self, next_: BatchedCellRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched cell run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(float(self.retries) + float(self.capacity), 2)

    def copy(self) -> BatchedCellRunSummary:
        return BatchedCellRunSummary(
            code=self.code,
            name=self.name,
            summary=self.summary,
            job_id=self.job_id,
            weight=self.weight,
            score=self.score,
            retries=self.retries,
            capacity=self.capacity,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_cell_run_summary(code: str, name: str) -> BatchedCellRunSummary:
    """Starts a batched cell run summary in status created."""
    return BatchedCellRunSummary(
        code=code,
        name=name,
        summary="",
        job_id="",
        weight=0.0,
        score=0.0,
        retries=0,
        capacity=0,
        floor_value=0.0,
        status=BatchedCellRunSummaryStatus.CREATED,
    )


class BatchedCellRunSummaryRule(Protocol):
    """A rule a batched cell run summary must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCellRunSummary) -> list[str]: ...


@dataclass
class BatchedCellRunSummaryJobIdLengthRule:
    max_length: int

    def check(self, item: BatchedCellRunSummary) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCellRunSummaryCodeLengthRule:
    max_length: int

    def check(self, item: BatchedCellRunSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCellRunSummaryCodePrefixRule:
    prefix: str

    def check(self, item: BatchedCellRunSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedCellRunSummaryRetriesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedCellRunSummary) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class BatchedCellRunSummaryValidator:
    """Runs every rule of a batched cell run summary."""

    rules: list[BatchedCellRunSummaryRule]

    def validate(self, item: BatchedCellRunSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedCellRunSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCellRunSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_cell_run_summary_validator() -> BatchedCellRunSummaryValidator:
    return BatchedCellRunSummaryValidator(
        rules=[BatchedCellRunSummaryJobIdLengthRule(max_length=86400), BatchedCellRunSummaryCodeLengthRule(max_length=3600), BatchedCellRunSummaryCodePrefixRule(prefix="ACM"), BatchedCellRunSummaryRetriesRangeRule(min=64, max=120)],
    )


class BatchedCellRunSummaryStore(Protocol):
    """Keeps batched cell run summaries by code."""

    def find(self, code: str) -> BatchedCellRunSummary | None: ...

    def save(self, item: BatchedCellRunSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCellRunSummary]: ...


@dataclass
class MemoryBatchedCellRunSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCellRunSummary]
    order: list[str]

    def find(self, code: str) -> BatchedCellRunSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCellRunSummary) -> None:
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

    def list(self) -> list[BatchedCellRunSummary]:
        out: list[BatchedCellRunSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_cell_run_summary_store() -> BatchedCellRunSummaryStore:
    return MemoryBatchedCellRunSummaryStore(items={}, order=[])


@dataclass
class CachedBatchedCellRunSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCellRunSummaryStore
    entries: dict[str, BatchedCellRunSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCellRunSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCellRunSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCellRunSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCellRunSummary]:
        return self.inner.list()


def new_cached_batched_cell_run_summary_store(
    inner: MemoryBatchedCellRunSummaryStore,
    ttl: int,
    clock: Clock,
) -> BatchedCellRunSummaryStore:
    return CachedBatchedCellRunSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCellRunSummaryQuery:
    """Selects batched cell run summaries. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCellRunSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCellRunSummary]) -> list[BatchedCellRunSummary]:
        matched: list[BatchedCellRunSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_cell_run_summaries(
    store: BatchedCellRunSummaryStore,
    query: BatchedCellRunSummaryQuery,
) -> list[BatchedCellRunSummary]:
    return query.apply(store.list())


class BatchedCellRunSummaryAdjuster(Protocol):
    """One step of the batched cell run summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCellRunSummary, value: float) -> float: ...


@dataclass
class MinimumBatchedCellRunSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedCellRunSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameBatchedCellRunSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedCellRunSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBatchedCellRunSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedCellRunSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedCellRunSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedCellRunSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBatchedCellRunSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedCellRunSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedCellRunSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedCellRunSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedCellRunSummaryEngine:
    """Runs the batched cell run summary steps in order and keeps a trace of each."""

    steps: list[BatchedCellRunSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedCellRunSummary) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedCellRunSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_cell_run_summary_engine(flags: Registry) -> BatchedCellRunSummaryEngine:
    return BatchedCellRunSummaryEngine(
        steps=[MinimumBatchedCellRunSummaryAdjuster(minimum=22.2), NameBatchedCellRunSummaryAdjuster(factors={"north": 0.89, "central": 1.15}), FlaggedBatchedCellRunSummaryAdjuster(flags=flags, flag="batched-cell-run-summary-manual", percent=-5.2), TieredBatchedCellRunSummaryAdjuster(bounds=[1293.0, 2920.0], rates=[1.16, 1.17]), PercentBatchedCellRunSummaryAdjuster(percent=24.3), RoundingBatchedCellRunSummaryAdjuster(step=0.05)],
        trace=[],
        floor=4.6,
        ceiling=75900.1,
    )


@dataclass
class BatchedCellRunSummaryView:
    """How screens and exports show a batched cell run summary."""

    code: str
    name_text: str
    summary_text: str
    job_id: str
    weight_text: str
    score: str
    retries_text: str
    capacity: str
    floor_value: str
    status_label: str


def to_batched_cell_run_summary_view(item: BatchedCellRunSummary) -> BatchedCellRunSummaryView:
    return BatchedCellRunSummaryView(
        code=item.code,
        name_text=truncate(item.name, 64),
        summary_text=item.summary,
        job_id=item.job_id,
        weight_text=format(item.weight, ".2f"),
        score=format(item.score, ".2f"),
        retries_text=str(item.retries),
        capacity=str(item.capacity),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_cell_run_summary_views(items: list[BatchedCellRunSummary]) -> list[BatchedCellRunSummaryView]:
    views: list[BatchedCellRunSummaryView] = []
    for item in items:
        views.append(to_batched_cell_run_summary_view(item))
    return views


def sum_batched_cell_run_summary_view(view: BatchedCellRunSummaryView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_score = float(view.score)
    parsed_retries = int(view.retries_text)
    return parsed_weight + parsed_score + float(parsed_retries)


@dataclass
class BatchedCellRunSummaryDesk:
    """Moves batched cell run summaries through their life cycle and keeps a journal of what it did."""

    store: BatchedCellRunSummaryStore
    validator: BatchedCellRunSummaryValidator
    clock: Clock
    journal: list[str]
    engine: BatchedCellRunSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedCellRunSummaryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedCellRunSummaryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run summary {code} not found")
        result = self.engine.run(item)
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


def new_batched_cell_run_summary_desk(
    store: BatchedCellRunSummaryStore,
    clock: Clock,
    flags: Registry,
) -> BatchedCellRunSummaryDesk:
    return BatchedCellRunSummaryDesk(
        store=store,
        validator=default_batched_cell_run_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_cell_run_summary_engine(flags),
    )


def normalize_batched_cell_run_summary_code(code: str) -> str:
    """Puts a batched cell run summary code in its canonical BCRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCRS-"):
        return clean
    return f"BCRS-{clean.replace(' ', '-')}"


def batched_cell_run_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_batched_cell_run_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-cell-run-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_cell_run_summary_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_adaptive_snapshot_claims_for_summary(items: list[AdaptiveSnapshotClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_batched_cell_run_summaries_from_claim(items: list[AdaptiveSnapshotClaim]) -> list[BatchedCellRunSummary]:
    out: list[BatchedCellRunSummary] = []
    for item in items:
        derived = new_batched_cell_run_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_batched_cell_run_summary(item: BatchedCellRunSummary) -> str:
    return normalize_adaptive_snapshot_claim_code(item.code)
