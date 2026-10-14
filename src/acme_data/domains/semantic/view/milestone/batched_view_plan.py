"""Batched view plans: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.proposal.strict_view_checkpoint import classify_strict_view_checkpoint
from acme_data.domains.semantic.view.proposal.view_proposal import ViewProposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedViewPlanStatus(StrEnum):
    """Where a batched view plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedViewPlan:
    """A batched view plan as the view team keeps it."""

    code: str
    title: str
    partition: str
    created_at: int
    attributes: dict[str, str]
    name: str
    external_ref: str
    category: str
    status: BatchedViewPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedViewPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedViewPlanStatus) -> bool:
        match self.status:
            case BatchedViewPlanStatus.OPEN:
                match next_:
                    case BatchedViewPlanStatus.REOPENED | BatchedViewPlanStatus.ARCHIVED:
                        return True
                return False
            case BatchedViewPlanStatus.IN_REVIEW:
                match next_:
                    case BatchedViewPlanStatus.RESOLVED | BatchedViewPlanStatus.ARCHIVED:
                        return True
                return False
            case BatchedViewPlanStatus.RESOLVED:
                return next_ == BatchedViewPlanStatus.REOPENED
            case BatchedViewPlanStatus.REOPENED:
                match next_:
                    case BatchedViewPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedViewPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched view plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> BatchedViewPlan:
        return BatchedViewPlan(
            code=self.code,
            title=self.title,
            partition=self.partition,
            created_at=self.created_at,
            attributes=self.attributes,
            name=self.name,
            external_ref=self.external_ref,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_view_plan(code: str, title: str) -> BatchedViewPlan:
    """Starts a batched view plan in status open."""
    return BatchedViewPlan(
        code=code,
        title=title,
        partition="",
        created_at=0,
        attributes={},
        name="",
        external_ref="",
        category="",
        status=BatchedViewPlanStatus.OPEN,
    )


class BatchedViewPlanRule(Protocol):
    """A rule a batched view plan must pass. Check returns its problems, or none."""

    def check(self, item: BatchedViewPlan) -> list[str]: ...


@dataclass
class BatchedViewPlanNameLengthRule:
    max_length: int

    def check(self, item: BatchedViewPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedViewPlanCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedViewPlan) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class BatchedViewPlanRequiredTitleRule:
    message: str

    def check(self, item: BatchedViewPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewPlanCodePrefixRule:
    prefix: str

    def check(self, item: BatchedViewPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedViewPlanRequiredNameRule:
    message: str

    def check(self, item: BatchedViewPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewPlanRequiredPartitionRule:
    message: str

    def check(self, item: BatchedViewPlan) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewPlanValidator:
    """Runs every rule of a batched view plan."""

    rules: list[BatchedViewPlanRule]

    def validate(self, item: BatchedViewPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedViewPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedViewPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_view_plan_validator() -> BatchedViewPlanValidator:
    return BatchedViewPlanValidator(
        rules=[BatchedViewPlanNameLengthRule(max_length=16), BatchedViewPlanCreatedAtRangeRule(min=255, max=1000), BatchedViewPlanRequiredTitleRule(message="batched view plan needs this field"), BatchedViewPlanCodePrefixRule(prefix="REF"), BatchedViewPlanRequiredNameRule(message="batched view plan needs this field"), BatchedViewPlanRequiredPartitionRule(message="batched view plan needs a value")],
    )


class BatchedViewPlanStore(Protocol):
    """Keeps batched view plans by code."""

    def find(self, code: str) -> BatchedViewPlan | None: ...

    def save(self, item: BatchedViewPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedViewPlan]: ...


@dataclass
class MemoryBatchedViewPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedViewPlan]
    order: list[str]

    def find(self, code: str) -> BatchedViewPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedViewPlan) -> None:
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

    def list(self) -> list[BatchedViewPlan]:
        out: list[BatchedViewPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_view_plan_store() -> BatchedViewPlanStore:
    return MemoryBatchedViewPlanStore(items={}, order=[])


@dataclass
class CachedBatchedViewPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedViewPlanStore
    entries: dict[str, BatchedViewPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedViewPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedViewPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedViewPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedViewPlan]:
        return self.inner.list()


def new_cached_batched_view_plan_store(
    inner: MemoryBatchedViewPlanStore,
    ttl: int,
    clock: Clock,
) -> BatchedViewPlanStore:
    return CachedBatchedViewPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BatchedViewPlanQuery:
    """Selects batched view plans. Empty fields match all."""

    category: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedViewPlan) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedViewPlan]) -> list[BatchedViewPlan]:
        matched: list[BatchedViewPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_view_plans(store: BatchedViewPlanStore, query: BatchedViewPlanQuery) -> list[BatchedViewPlan]:
    return query.apply(store.list())


class BatchedViewPlanFactor(Protocol):
    """One step of the batched view plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedViewPlan, value: float) -> float: ...


@dataclass
class RoundingBatchedViewPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedViewPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBatchedViewPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedViewPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBatchedViewPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedViewPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBatchedViewPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedViewPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedViewPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedViewPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedViewPlanEngine:
    """Runs the batched view plan steps in order and keeps a trace of each."""

    steps: list[BatchedViewPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedViewPlan) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedViewPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_view_plan_engine(flags: Registry) -> BatchedViewPlanEngine:
    return BatchedViewPlanEngine(
        steps=[RoundingBatchedViewPlanAdjuster(step=0.05), MinimumBatchedViewPlanAdjuster(minimum=27.8), PercentBatchedViewPlanAdjuster(percent=-10.3), FlaggedBatchedViewPlanAdjuster(flags=flags, flag="batched-view-plan-global", percent=-0.5), TieredBatchedViewPlanAdjuster(bounds=[9274.0, 9737.0], rates=[0.96, 0.84])],
        trace=[],
        floor=0.9,
        ceiling=94526.5,
    )


@dataclass
class BatchedViewPlanView:
    """How screens and exports show a batched view plan."""

    code: str
    title: str
    partition: str
    created_at: str
    name_text: str
    external_ref: str
    category_text: str
    status_label: str


def to_batched_view_plan_view(item: BatchedViewPlan) -> BatchedViewPlanView:
    return BatchedViewPlanView(
        code=item.code,
        title=item.title,
        partition=truncate(item.partition, 80),
        created_at=str(item.created_at),
        name_text=item.name,
        external_ref=item.external_ref,
        category_text=truncate(item.category, 40),
        status_label=f"{item.status}".upper(),
    )


def to_batched_view_plan_views(items: list[BatchedViewPlan]) -> list[BatchedViewPlanView]:
    views: list[BatchedViewPlanView] = []
    for item in items:
        views.append(to_batched_view_plan_view(item))
    return views


def sum_batched_view_plan_view(view: BatchedViewPlanView) -> float:
    parsed_created_at = int(view.created_at)
    return float(parsed_created_at)


@dataclass
class BatchedViewPlanReport:
    """Totals of batched view plans by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_batched_view_plan_report(title: str, items: list[BatchedViewPlan], clock: Clock) -> BatchedViewPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedViewPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedViewPlanWorkflow:
    """Moves batched view plans through their life cycle and keeps a journal of what it did."""

    store: BatchedViewPlanStore
    validator: BatchedViewPlanValidator
    clock: Clock
    journal: list[str]
    engine: BatchedViewPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched view plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedViewPlanStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched view plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedViewPlanStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched view plan {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_view_plan_workflow(
    store: BatchedViewPlanStore,
    clock: Clock,
    flags: Registry,
) -> BatchedViewPlanWorkflow:
    return BatchedViewPlanWorkflow(
        store=store,
        validator=default_batched_view_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_view_plan_engine(flags),
    )


def batched_view_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def batched_view_plan_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_view_proposals_for_plan(items: list[ViewProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_batched_view_plans_from_proposal(items: list[ViewProposal]) -> list[BatchedViewPlan]:
    out: list[BatchedViewPlan] = []
    for item in items:
        derived = new_batched_view_plan(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_batched_view_plan(item: BatchedViewPlan) -> str:
    return classify_strict_view_checkpoint(item.measured_value())
