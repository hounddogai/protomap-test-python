"""Pending metric milestones: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.targets.pending_variant_adjustment import (
    pending_variant_adjustment_bucket,
)
from acme_data.domains.experimentation.variant.targets.regional_variant_summary import RegionalVariantSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingMetricMilestoneStatus(StrEnum):
    """Where a pending metric milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingMetricMilestone:
    """One pending metric milestone, with what the planners need to act on it."""

    code: str
    name: str
    summary: str
    limit: int
    weight: float
    quantity: int
    status: PendingMetricMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMetricMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingMetricMilestoneStatus) -> bool:
        match self.status:
            case PendingMetricMilestoneStatus.CREATED:
                return next_ == PendingMetricMilestoneStatus.RETIRED
            case PendingMetricMilestoneStatus.VALIDATED:
                match next_:
                    case PendingMetricMilestoneStatus.PUBLISHED | PendingMetricMilestoneStatus.RETIRED:
                        return True
                return False
            case PendingMetricMilestoneStatus.PUBLISHED:
                match next_:
                    case PendingMetricMilestoneStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingMetricMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending metric milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(self.weight * float(self.limit), 2)

    def copy(self) -> PendingMetricMilestone:
        return PendingMetricMilestone(
            code=self.code,
            name=self.name,
            summary=self.summary,
            limit=self.limit,
            weight=self.weight,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_metric_milestone(code: str, name: str) -> PendingMetricMilestone:
    """Starts a pending metric milestone in status created."""
    return PendingMetricMilestone(
        code=code,
        name=name,
        summary="",
        limit=0,
        weight=0.0,
        quantity=0,
        status=PendingMetricMilestoneStatus.CREATED,
    )


class PendingMetricMilestoneRule(Protocol):
    """A rule a pending metric milestone must pass. Check returns its problems, or none."""

    def check(self, item: PendingMetricMilestone) -> list[str]: ...


@dataclass
class PendingMetricMilestoneLimitRangeRule:
    min: int
    max: int

    def check(self, item: PendingMetricMilestone) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingMetricMilestoneRequiredCodeRule:
    message: str

    def check(self, item: PendingMetricMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingMetricMilestoneRequiredSummaryRule:
    message: str

    def check(self, item: PendingMetricMilestone) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingMetricMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: PendingMetricMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMetricMilestoneValidator:
    """Runs every rule of a pending metric milestone."""

    rules: list[PendingMetricMilestoneRule]

    def validate(self, item: PendingMetricMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingMetricMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingMetricMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_metric_milestone_validator() -> PendingMetricMilestoneValidator:
    return PendingMetricMilestoneValidator(
        rules=[PendingMetricMilestoneLimitRangeRule(min=16, max=80), PendingMetricMilestoneRequiredCodeRule(message="pending metric milestone needs a value"), PendingMetricMilestoneRequiredSummaryRule(message="pending metric milestone needs an entry"), PendingMetricMilestoneCodeLengthRule(max_length=120)],
    )


class PendingMetricMilestoneStore(Protocol):
    """Keeps pending metric milestones by code."""

    def find(self, code: str) -> PendingMetricMilestone | None: ...

    def save(self, item: PendingMetricMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingMetricMilestone]: ...


@dataclass
class MemoryPendingMetricMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingMetricMilestone]
    order: list[str]

    def find(self, code: str) -> PendingMetricMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingMetricMilestone) -> None:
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

    def list(self) -> list[PendingMetricMilestone]:
        out: list[PendingMetricMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_metric_milestone_store() -> PendingMetricMilestoneStore:
    return MemoryPendingMetricMilestoneStore(items={}, order=[])


@dataclass
class CachedPendingMetricMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingMetricMilestoneStore
    entries: dict[str, PendingMetricMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingMetricMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingMetricMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingMetricMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingMetricMilestone]:
        return self.inner.list()


def new_cached_pending_metric_milestone_store(
    inner: MemoryPendingMetricMilestoneStore,
    ttl: int,
    clock: Clock,
) -> PendingMetricMilestoneStore:
    return CachedPendingMetricMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingMetricMilestoneQuery:
    """Selects pending metric milestones. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingMetricMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingMetricMilestone]) -> list[PendingMetricMilestone]:
        matched: list[PendingMetricMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_metric_milestones(
    store: PendingMetricMilestoneStore,
    query: PendingMetricMilestoneQuery,
) -> list[PendingMetricMilestone]:
    return query.apply(store.list())


@dataclass
class PendingMetricMilestoneReport:
    """Totals of pending metric milestones by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_pending_metric_milestone_report(
    title: str,
    items: list[PendingMetricMilestone],
    clock: Clock,
) -> PendingMetricMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingMetricMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingMetricMilestoneManager:
    """Moves pending metric milestones through their life cycle and keeps a journal of what it did."""

    store: PendingMetricMilestoneStore
    validator: PendingMetricMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending metric milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingMetricMilestoneStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending metric milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingMetricMilestoneStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_pending_metric_milestone_manager(
    store: PendingMetricMilestoneStore,
    clock: Clock,
) -> PendingMetricMilestoneManager:
    return PendingMetricMilestoneManager(
        store=store,
        validator=default_pending_metric_milestone_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_metric_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-metric-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_metric_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_metric_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52071.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52071.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_pending_metric_milestone_code(code: str) -> str:
    """Puts a pending metric milestone code in its canonical PMM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PMM-"):
        return clean
    return f"PMM-{clean.replace(' ', '-')}"


def summarize_regional_variant_summaries_for_milestone(items: list[RegionalVariantSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_pending_metric_milestones_from_summary(
    items: list[RegionalVariantSummary],
) -> list[PendingMetricMilestone]:
    out: list[PendingMetricMilestone] = []
    for item in items:
        derived = new_pending_metric_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_pending_metric_milestone(item: PendingMetricMilestone) -> str:
    return pending_variant_adjustment_bucket(item.projected_value())
