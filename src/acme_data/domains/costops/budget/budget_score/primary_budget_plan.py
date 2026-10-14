"""Primary budget plans: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.capped_cluster_window.batched_idle_cluster_batch import (
    BatchedIdleClusterBatch,
)
from acme_data.domains.costops.idle_cluster.capped_cluster_window.weighted_idle_cluster_mapping import (
    classify_weighted_idle_cluster_mapping,
)
from acme_data.domains.costops.query_cost.manifests.fallback_query_cost_assignment import (
    FallbackQueryCostAssignment,
)
from acme_data.domains.costops.query_cost.manifests.strict_query_cost_checkpoint import (
    strict_query_cost_checkpoint_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PrimaryBudgetPlanStatus(StrEnum):
    """Where a primary budget plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryBudgetPlan:
    """The record of a primary budget plan and its current status."""

    code: str
    label: str
    watermark: int
    margin: float
    channel: str
    visible: bool
    status: PrimaryBudgetPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryBudgetPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryBudgetPlanStatus) -> bool:
        match self.status:
            case PrimaryBudgetPlanStatus.CREATED:
                match next_:
                    case PrimaryBudgetPlanStatus.PUBLISHED:
                        return True
                return False
            case PrimaryBudgetPlanStatus.VALIDATED:
                return next_ == PrimaryBudgetPlanStatus.PUBLISHED or next_ == PrimaryBudgetPlanStatus.RETIRED
            case PrimaryBudgetPlanStatus.PUBLISHED:
                match next_:
                    case PrimaryBudgetPlanStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryBudgetPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary budget plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary budget plan'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.margin + float(self.watermark), 2)

    def copy(self) -> PrimaryBudgetPlan:
        return PrimaryBudgetPlan(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            margin=self.margin,
            channel=self.channel,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_budget_plan(code: str, label: str) -> PrimaryBudgetPlan:
    """Starts a primary budget plan in status created."""
    return PrimaryBudgetPlan(
        code=code,
        label=label,
        watermark=0,
        margin=0.0,
        channel="",
        visible=False,
        status=PrimaryBudgetPlanStatus.CREATED,
    )


class PrimaryBudgetPlanRule(Protocol):
    """A rule a primary budget plan must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryBudgetPlan) -> list[str]: ...


@dataclass
class PrimaryBudgetPlanChannelLengthRule:
    max_length: int

    def check(self, item: PrimaryBudgetPlan) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBudgetPlanAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PrimaryBudgetPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class PrimaryBudgetPlanCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryBudgetPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBudgetPlanRequiredCodeRule:
    message: str

    def check(self, item: PrimaryBudgetPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryBudgetPlanWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryBudgetPlan) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class PrimaryBudgetPlanVisibleGuardRule:
    limit: int

    def check(self, item: PrimaryBudgetPlan) -> list[str]:
        if item.visible and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while visible"]
        return []


@dataclass
class PrimaryBudgetPlanValidator:
    """Runs every rule of a primary budget plan."""

    rules: list[PrimaryBudgetPlanRule]

    def validate(self, item: PrimaryBudgetPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryBudgetPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryBudgetPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_budget_plan_validator() -> PrimaryBudgetPlanValidator:
    return PrimaryBudgetPlanValidator(
        rules=[PrimaryBudgetPlanChannelLengthRule(max_length=1000), PrimaryBudgetPlanAllowedLabelRule(allowed=["lenient", "primary"]), PrimaryBudgetPlanCodeLengthRule(max_length=80), PrimaryBudgetPlanRequiredCodeRule(message="primary budget plan needs a value"), PrimaryBudgetPlanWatermarkRangeRule(min=3600, max=86400), PrimaryBudgetPlanVisibleGuardRule(limit=120)],
    )


class PrimaryBudgetPlanStore(Protocol):
    """Keeps primary budget plans by code."""

    def find(self, code: str) -> PrimaryBudgetPlan | None: ...

    def save(self, item: PrimaryBudgetPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryBudgetPlan]: ...


@dataclass
class MemoryPrimaryBudgetPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryBudgetPlan]
    order: list[str]

    def find(self, code: str) -> PrimaryBudgetPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryBudgetPlan) -> None:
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

    def list(self) -> list[PrimaryBudgetPlan]:
        out: list[PrimaryBudgetPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_budget_plan_store() -> PrimaryBudgetPlanStore:
    return MemoryPrimaryBudgetPlanStore(items={}, order=[])


@dataclass
class CachedPrimaryBudgetPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryBudgetPlanStore
    entries: dict[str, PrimaryBudgetPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryBudgetPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryBudgetPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryBudgetPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryBudgetPlan]:
        return self.inner.list()


def new_cached_primary_budget_plan_store(
    inner: MemoryPrimaryBudgetPlanStore,
    ttl: int,
    clock: Clock,
) -> PrimaryBudgetPlanStore:
    return CachedPrimaryBudgetPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PrimaryBudgetPlanQuery:
    """Selects primary budget plans. Empty fields match all."""

    channel: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryBudgetPlan) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryBudgetPlan]) -> list[PrimaryBudgetPlan]:
        matched: list[PrimaryBudgetPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_budget_plans(
    store: PrimaryBudgetPlanStore,
    query: PrimaryBudgetPlanQuery,
) -> list[PrimaryBudgetPlan]:
    return query.apply(store.list())


@dataclass
class PrimaryBudgetPlanDesk:
    """Moves primary budget plans through their life cycle and keeps a journal of what it did."""

    store: PrimaryBudgetPlanStore
    validator: PrimaryBudgetPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary budget plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryBudgetPlanStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary budget plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryBudgetPlanStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_primary_budget_plan_desk(store: PrimaryBudgetPlanStore, clock: Clock) -> PrimaryBudgetPlanDesk:
    return PrimaryBudgetPlanDesk(
        store=store,
        validator=default_primary_budget_plan_validator(),
        clock=clock,
        journal=[],
    )


def primary_budget_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_primary_budget_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_budget_plan_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_primary_budget_plan_code(code: str) -> str:
    """Puts a primary budget plan code in its canonical PBP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PBP-"):
        return clean
    return f"PBP-{clean.replace(' ', '-')}"


def summarize_fallback_query_cost_assignments_for_plan(
    items: list[FallbackQueryCostAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_primary_budget_plans_from_assignment(
    items: list[FallbackQueryCostAssignment],
) -> list[PrimaryBudgetPlan]:
    out: list[PrimaryBudgetPlan] = []
    for item in items:
        derived = new_primary_budget_plan(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_primary_budget_plan(item: PrimaryBudgetPlan) -> float:
    return strict_query_cost_checkpoint_weight(3, True)


def summarize_batched_idle_cluster_batches_for_plan(items: list[BatchedIdleClusterBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_primary_budget_plans_from_batch(items: list[BatchedIdleClusterBatch]) -> list[PrimaryBudgetPlan]:
    out: list[PrimaryBudgetPlan] = []
    for item in items:
        derived = new_primary_budget_plan(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_primary_budget_plan(item: PrimaryBudgetPlan) -> str:
    return classify_weighted_idle_cluster_mapping(item.weighted_exposure())
