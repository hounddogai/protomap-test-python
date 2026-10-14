"""Batched warehouse credit milestones: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedWarehouseCreditMilestoneStatus(StrEnum):
    """Where a batched warehouse credit milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedWarehouseCreditMilestone:
    """A batched warehouse credit milestone as the warehouse credit team keeps it."""

    code: str
    title: str
    external_ref: str
    null_ratio: float
    contact_email: str
    visible: bool
    segment: str
    status: BatchedWarehouseCreditMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedWarehouseCreditMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedWarehouseCreditMilestoneStatus) -> bool:
        match self.status:
            case BatchedWarehouseCreditMilestoneStatus.CREATED:
                match next_:
                    case BatchedWarehouseCreditMilestoneStatus.RETIRED:
                        return True
                return False
            case BatchedWarehouseCreditMilestoneStatus.VALIDATED:
                match next_:
                    case BatchedWarehouseCreditMilestoneStatus.PUBLISHED | BatchedWarehouseCreditMilestoneStatus.RETIRED:
                        return True
                return False
            case BatchedWarehouseCreditMilestoneStatus.PUBLISHED:
                return next_ == BatchedWarehouseCreditMilestoneStatus.RETIRED
        return False

    def move_to(self, next_: BatchedWarehouseCreditMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched warehouse credit milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> BatchedWarehouseCreditMilestone:
        return BatchedWarehouseCreditMilestone(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            null_ratio=self.null_ratio,
            contact_email=self.contact_email,
            visible=self.visible,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_warehouse_credit_milestone(code: str, title: str) -> BatchedWarehouseCreditMilestone:
    """Starts a batched warehouse credit milestone in status created."""
    return BatchedWarehouseCreditMilestone(
        code=code,
        title=title,
        external_ref="",
        null_ratio=0.0,
        contact_email="",
        visible=False,
        segment="",
        status=BatchedWarehouseCreditMilestoneStatus.CREATED,
    )


class BatchedWarehouseCreditMilestoneRule(Protocol):
    """A rule a batched warehouse credit milestone must pass. Check returns its problems, or none."""

    def check(self, item: BatchedWarehouseCreditMilestone) -> list[str]: ...


@dataclass
class BatchedWarehouseCreditMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: BatchedWarehouseCreditMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedWarehouseCreditMilestoneRequiredTitleRule:
    message: str

    def check(self, item: BatchedWarehouseCreditMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedWarehouseCreditMilestoneRequiredContactEmailRule:
    message: str

    def check(self, item: BatchedWarehouseCreditMilestone) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedWarehouseCreditMilestoneValidator:
    """Runs every rule of a batched warehouse credit milestone."""

    rules: list[BatchedWarehouseCreditMilestoneRule]

    def validate(self, item: BatchedWarehouseCreditMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedWarehouseCreditMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedWarehouseCreditMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_warehouse_credit_milestone_validator() -> BatchedWarehouseCreditMilestoneValidator:
    return BatchedWarehouseCreditMilestoneValidator(
        rules=[BatchedWarehouseCreditMilestoneCodeLengthRule(max_length=80), BatchedWarehouseCreditMilestoneRequiredTitleRule(message="batched warehouse credit milestone needs this field"), BatchedWarehouseCreditMilestoneRequiredContactEmailRule(message="batched warehouse credit milestone needs an entry")],
    )


class BatchedWarehouseCreditMilestoneStore(Protocol):
    """Keeps batched warehouse credit milestones by code."""

    def find(self, code: str) -> BatchedWarehouseCreditMilestone | None: ...

    def save(self, item: BatchedWarehouseCreditMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedWarehouseCreditMilestone]: ...


@dataclass
class MemoryBatchedWarehouseCreditMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedWarehouseCreditMilestone]
    order: list[str]

    def find(self, code: str) -> BatchedWarehouseCreditMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedWarehouseCreditMilestone) -> None:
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

    def list(self) -> list[BatchedWarehouseCreditMilestone]:
        out: list[BatchedWarehouseCreditMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_warehouse_credit_milestone_store() -> BatchedWarehouseCreditMilestoneStore:
    return MemoryBatchedWarehouseCreditMilestoneStore(items={}, order=[])


@dataclass
class CachedBatchedWarehouseCreditMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedWarehouseCreditMilestoneStore
    entries: dict[str, BatchedWarehouseCreditMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedWarehouseCreditMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedWarehouseCreditMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedWarehouseCreditMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedWarehouseCreditMilestone]:
        return self.inner.list()


def new_cached_batched_warehouse_credit_milestone_store(
    inner: MemoryBatchedWarehouseCreditMilestoneStore,
    ttl: int,
    clock: Clock,
) -> BatchedWarehouseCreditMilestoneStore:
    return CachedBatchedWarehouseCreditMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedWarehouseCreditMilestoneQuery:
    """Selects batched warehouse credit milestones. Empty fields match all."""

    segment: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedWarehouseCreditMilestone) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedWarehouseCreditMilestone]) -> list[BatchedWarehouseCreditMilestone]:
        matched: list[BatchedWarehouseCreditMilestone] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_warehouse_credit_milestones(
    store: BatchedWarehouseCreditMilestoneStore,
    query: BatchedWarehouseCreditMilestoneQuery,
) -> list[BatchedWarehouseCreditMilestone]:
    return query.apply(store.list())


class BatchedWarehouseCreditMilestoneStep(Protocol):
    """One step of the batched warehouse credit milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedWarehouseCreditMilestone, value: float) -> float: ...


@dataclass
class FlaggedBatchedWarehouseCreditMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedWarehouseCreditMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedWarehouseCreditMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedWarehouseCreditMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBatchedWarehouseCreditMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedWarehouseCreditMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedWarehouseCreditMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedWarehouseCreditMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBatchedWarehouseCreditMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedWarehouseCreditMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedWarehouseCreditMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedWarehouseCreditMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedWarehouseCreditMilestoneEngine:
    """Runs the batched warehouse credit milestone steps in order and keeps a trace of each."""

    steps: list[BatchedWarehouseCreditMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedWarehouseCreditMilestone) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedWarehouseCreditMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_warehouse_credit_milestone_engine(flags: Registry) -> BatchedWarehouseCreditMilestoneEngine:
    return BatchedWarehouseCreditMilestoneEngine(
        steps=[FlaggedBatchedWarehouseCreditMilestoneAdjuster(flags=flags, flag="batched-warehouse-credit-milestone-primary", percent=-5.1), MinimumBatchedWarehouseCreditMilestoneAdjuster(minimum=21.3), CapBatchedWarehouseCreditMilestoneAdjuster(cap=35947.0), RoundingBatchedWarehouseCreditMilestoneAdjuster(step=0.5), PercentBatchedWarehouseCreditMilestoneAdjuster(percent=-2.9), TieredBatchedWarehouseCreditMilestoneAdjuster(bounds=[2700.0, 2705.0, 4014.0, 7328.0], rates=[1.08, 1.15, 0.95, 0.92])],
        trace=[],
        floor=4.6,
        ceiling=60714.7,
    )


@dataclass
class BatchedWarehouseCreditMilestoneReport:
    """Totals of batched warehouse credit milestones by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_batched_warehouse_credit_milestone_report(
    title: str,
    items: list[BatchedWarehouseCreditMilestone],
    clock: Clock,
) -> BatchedWarehouseCreditMilestoneReport:
    groups: dict[str, list[BatchedWarehouseCreditMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedWarehouseCreditMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BatchedWarehouseCreditMilestoneReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


@dataclass
class BatchedWarehouseCreditMilestoneDesk:
    """Moves batched warehouse credit milestones through their life cycle and keeps a journal of what it did."""

    store: BatchedWarehouseCreditMilestoneStore
    validator: BatchedWarehouseCreditMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: BatchedWarehouseCreditMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched warehouse credit milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedWarehouseCreditMilestoneStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched warehouse credit milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedWarehouseCreditMilestoneStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched warehouse credit milestone {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_batched_warehouse_credit_milestone_desk(
    store: BatchedWarehouseCreditMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> BatchedWarehouseCreditMilestoneDesk:
    return BatchedWarehouseCreditMilestoneDesk(
        store=store,
        validator=default_batched_warehouse_credit_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_warehouse_credit_milestone_engine(flags),
    )


def probe_batched_warehouse_credit_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-warehouse-credit-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_warehouse_credit_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
