"""Primary partition plan audits: the record, its stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.global_topic_metric.topic_request import TopicRequest, classify_topic_request
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryPartitionPlanAuditStatus(StrEnum):
    """Where a primary partition plan audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryPartitionPlanAudit:
    """One primary partition plan audit, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    job_id: str
    weight: float
    status: PrimaryPartitionPlanAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPartitionPlanAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPartitionPlanAuditStatus) -> bool:
        match self.status:
            case PrimaryPartitionPlanAuditStatus.CREATED:
                return next_ == PrimaryPartitionPlanAuditStatus.VALIDATED or next_ == PrimaryPartitionPlanAuditStatus.RETIRED
            case PrimaryPartitionPlanAuditStatus.VALIDATED:
                return next_ == PrimaryPartitionPlanAuditStatus.RETIRED
            case PrimaryPartitionPlanAuditStatus.PUBLISHED:
                return next_ == PrimaryPartitionPlanAuditStatus.RETIRED
        return False

    def move_to(self, next_: PrimaryPartitionPlanAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary partition plan audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> PrimaryPartitionPlanAudit:
        return PrimaryPartitionPlanAudit(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            job_id=self.job_id,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_partition_plan_audit(code: str, title: str) -> PrimaryPartitionPlanAudit:
    """Starts a primary partition plan audit in status created."""
    return PrimaryPartitionPlanAudit(
        code=code,
        title=title,
        dataset_id="",
        job_id="",
        weight=0.0,
        status=PrimaryPartitionPlanAuditStatus.CREATED,
    )


class PrimaryPartitionPlanAuditStore(Protocol):
    """Keeps primary partition plan audits by code."""

    def find(self, code: str) -> PrimaryPartitionPlanAudit | None: ...

    def save(self, item: PrimaryPartitionPlanAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryPartitionPlanAudit]: ...


@dataclass
class MemoryPrimaryPartitionPlanAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryPartitionPlanAudit]
    order: list[str]

    def find(self, code: str) -> PrimaryPartitionPlanAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryPartitionPlanAudit) -> None:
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

    def list(self) -> list[PrimaryPartitionPlanAudit]:
        out: list[PrimaryPartitionPlanAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_partition_plan_audit_store() -> PrimaryPartitionPlanAuditStore:
    return MemoryPrimaryPartitionPlanAuditStore(items={}, order=[])


@dataclass
class CachedPrimaryPartitionPlanAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryPartitionPlanAuditStore
    entries: dict[str, PrimaryPartitionPlanAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryPartitionPlanAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryPartitionPlanAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryPartitionPlanAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryPartitionPlanAudit]:
        return self.inner.list()


def new_cached_primary_partition_plan_audit_store(
    inner: MemoryPrimaryPartitionPlanAuditStore,
    ttl: int,
    clock: Clock,
) -> PrimaryPartitionPlanAuditStore:
    return CachedPrimaryPartitionPlanAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryPartitionPlanAuditQuery:
    """Selects primary partition plan audits. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryPartitionPlanAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryPartitionPlanAudit]) -> list[PrimaryPartitionPlanAudit]:
        matched: list[PrimaryPartitionPlanAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_partition_plan_audits(
    store: PrimaryPartitionPlanAuditStore,
    query: PrimaryPartitionPlanAuditQuery,
) -> list[PrimaryPartitionPlanAudit]:
    return query.apply(store.list())


class PrimaryPartitionPlanAuditModifier(Protocol):
    """One step of the primary partition plan audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryPartitionPlanAudit, value: float) -> float: ...


@dataclass
class FlaggedPrimaryPartitionPlanAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryPartitionPlanAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryPartitionPlanAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryPartitionPlanAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPrimaryPartitionPlanAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryPartitionPlanAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPrimaryPartitionPlanAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryPartitionPlanAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryPartitionPlanAuditWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: PrimaryPartitionPlanAudit, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class MinimumPrimaryPartitionPlanAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryPartitionPlanAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryPartitionPlanAuditEngine:
    """Runs the primary partition plan audit steps in order and keeps a trace of each."""

    steps: list[PrimaryPartitionPlanAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryPartitionPlanAudit) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PrimaryPartitionPlanAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_partition_plan_audit_engine(flags: Registry) -> PrimaryPartitionPlanAuditEngine:
    return PrimaryPartitionPlanAuditEngine(
        steps=[FlaggedPrimaryPartitionPlanAuditAdjuster(flags=flags, flag="primary-partition-plan-audit-seasonal", percent=-4.4), TieredPrimaryPartitionPlanAuditAdjuster(bounds=[1435.0, 4317.0], rates=[1.07, 0.84]), CapPrimaryPartitionPlanAuditAdjuster(cap=22958.0), RoundingPrimaryPartitionPlanAuditAdjuster(step=0.1), PrimaryPartitionPlanAuditWeightOffsetAdjuster(weight=0.69), MinimumPrimaryPartitionPlanAuditAdjuster(minimum=15.8)],
        trace=[],
        floor=1.5,
        ceiling=53779.1,
    )


@dataclass
class PrimaryPartitionPlanAuditView:
    """How screens and exports show a primary partition plan audit."""

    code: str
    title: str
    dataset_id: str
    job_id_text: str
    weight: str
    status_label: str


def to_primary_partition_plan_audit_view(item: PrimaryPartitionPlanAudit) -> PrimaryPartitionPlanAuditView:
    return PrimaryPartitionPlanAuditView(
        code=item.code,
        title=truncate(item.title, 64),
        dataset_id=item.dataset_id,
        job_id_text=item.job_id,
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_partition_plan_audit_views(
    items: list[PrimaryPartitionPlanAudit],
) -> list[PrimaryPartitionPlanAuditView]:
    views: list[PrimaryPartitionPlanAuditView] = []
    for item in items:
        views.append(to_primary_partition_plan_audit_view(item))
    return views


def sum_primary_partition_plan_audit_view(view: PrimaryPartitionPlanAuditView) -> float:
    parsed_weight = float(view.weight)
    return parsed_weight


@dataclass
class PrimaryPartitionPlanAuditReport:
    """Totals of primary partition plan audits by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_primary_partition_plan_audit_report(
    title: str,
    items: list[PrimaryPartitionPlanAudit],
    clock: Clock,
) -> PrimaryPartitionPlanAuditReport:
    groups: dict[str, list[PrimaryPartitionPlanAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryPartitionPlanAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryPartitionPlanAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_primary_partition_plan_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-partition-plan-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_partition_plan_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_partition_plan_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_partition_plan_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_topic_requests_for_audit(items: list[TopicRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_partition_plan_audits_from_request(items: list[TopicRequest]) -> list[PrimaryPartitionPlanAudit]:
    out: list[PrimaryPartitionPlanAudit] = []
    for item in items:
        derived = new_primary_partition_plan_audit(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_primary_partition_plan_audit(item: PrimaryPartitionPlanAudit) -> str:
    return classify_topic_request(item.measured_value())
