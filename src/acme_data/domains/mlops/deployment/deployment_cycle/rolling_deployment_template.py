"""Rolling deployment templates: the record, its stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.run_rule.lenient_training_run_baseline import (
    lenient_training_run_baseline_bucket,
)
from acme_data.domains.mlops.training_run.run_rule.tiered_training_run_agreement import TieredTrainingRunAgreement
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingDeploymentTemplateStatus(StrEnum):
    """Where a rolling deployment template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingDeploymentTemplate:
    """A rolling deployment template. Its code is unique within a tenant."""

    code: str
    label: str
    owner_id: str
    active: bool
    revision: int
    status: RollingDeploymentTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDeploymentTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingDeploymentTemplateStatus) -> bool:
        match self.status:
            case RollingDeploymentTemplateStatus.DRAFT:
                match next_:
                    case RollingDeploymentTemplateStatus.PENDING | RollingDeploymentTemplateStatus.ACTIVE:
                        return True
                return False
            case RollingDeploymentTemplateStatus.PENDING:
                return next_ == RollingDeploymentTemplateStatus.SUSPENDED
            case RollingDeploymentTemplateStatus.ACTIVE:
                match next_:
                    case RollingDeploymentTemplateStatus.SUSPENDED:
                        return True
                return False
            case RollingDeploymentTemplateStatus.SUSPENDED:
                return next_ == RollingDeploymentTemplateStatus.CLOSED
        return False

    def move_to(self, next_: RollingDeploymentTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling deployment template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> RollingDeploymentTemplate:
        return RollingDeploymentTemplate(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            active=self.active,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_deployment_template(code: str, label: str) -> RollingDeploymentTemplate:
    """Starts a rolling deployment template in status draft."""
    return RollingDeploymentTemplate(
        code=code,
        label=label,
        owner_id="",
        active=False,
        revision=0,
        status=RollingDeploymentTemplateStatus.DRAFT,
    )


class RollingDeploymentTemplateStore(Protocol):
    """Keeps rolling deployment templates by code."""

    def find(self, code: str) -> RollingDeploymentTemplate | None: ...

    def save(self, item: RollingDeploymentTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDeploymentTemplate]: ...


@dataclass
class MemoryRollingDeploymentTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDeploymentTemplate]
    order: list[str]

    def find(self, code: str) -> RollingDeploymentTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDeploymentTemplate) -> None:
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

    def list(self) -> list[RollingDeploymentTemplate]:
        out: list[RollingDeploymentTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_deployment_template_store() -> RollingDeploymentTemplateStore:
    return MemoryRollingDeploymentTemplateStore(items={}, order=[])


@dataclass
class CachedRollingDeploymentTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDeploymentTemplateStore
    entries: dict[str, RollingDeploymentTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDeploymentTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDeploymentTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDeploymentTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDeploymentTemplate]:
        return self.inner.list()


def new_cached_rolling_deployment_template_store(
    inner: MemoryRollingDeploymentTemplateStore,
    ttl: int,
    clock: Clock,
) -> RollingDeploymentTemplateStore:
    return CachedRollingDeploymentTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDeploymentTemplateQuery:
    """Selects rolling deployment templates. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDeploymentTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDeploymentTemplate]) -> list[RollingDeploymentTemplate]:
        matched: list[RollingDeploymentTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_deployment_templates(
    store: RollingDeploymentTemplateStore,
    query: RollingDeploymentTemplateQuery,
) -> list[RollingDeploymentTemplate]:
    return query.apply(store.list())


class RollingDeploymentTemplateStep(Protocol):
    """One step of the rolling deployment template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDeploymentTemplate, value: float) -> float: ...


@dataclass
class RoundingRollingDeploymentTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingDeploymentTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingDeploymentTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingDeploymentTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingDeploymentTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingDeploymentTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollingDeploymentTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingDeploymentTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingDeploymentTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDeploymentTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingDeploymentTemplateEngine:
    """Runs the rolling deployment template steps in order and keeps a trace of each."""

    steps: list[RollingDeploymentTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingDeploymentTemplate) -> float:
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

    def evaluate_all(self, items: list[RollingDeploymentTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_deployment_template_engine(flags: Registry) -> RollingDeploymentTemplateEngine:
    return RollingDeploymentTemplateEngine(
        steps=[RoundingRollingDeploymentTemplateAdjuster(step=0.5), PercentRollingDeploymentTemplateAdjuster(percent=-8.3), CapRollingDeploymentTemplateAdjuster(cap=2874.0), FlaggedRollingDeploymentTemplateAdjuster(flags=flags, flag="rolling-deployment-template-rolling", percent=4.9), MinimumRollingDeploymentTemplateAdjuster(minimum=37.3)],
        trace=[],
        floor=0.4,
        ceiling=47844.1,
    )


@dataclass
class RollingDeploymentTemplateView:
    """How screens and exports show a rolling deployment template."""

    code: str
    label_text: str
    owner_id: str
    active: str
    revision: str
    status_label: str


def to_rolling_deployment_template_view(item: RollingDeploymentTemplate) -> RollingDeploymentTemplateView:
    return RollingDeploymentTemplateView(
        code=item.code,
        label_text=item.label,
        owner_id=item.owner_id,
        active=f"{item.active}",
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_deployment_template_views(
    items: list[RollingDeploymentTemplate],
) -> list[RollingDeploymentTemplateView]:
    views: list[RollingDeploymentTemplateView] = []
    for item in items:
        views.append(to_rolling_deployment_template_view(item))
    return views


def sum_rolling_deployment_template_view(view: RollingDeploymentTemplateView) -> float:
    parsed_revision = int(view.revision)
    return float(parsed_revision)


@dataclass
class RollingDeploymentTemplateReport:
    """Totals of rolling deployment templates by label."""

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


def build_rolling_deployment_template_report(
    title: str,
    items: list[RollingDeploymentTemplate],
    clock: Clock,
) -> RollingDeploymentTemplateReport:
    groups: dict[str, list[RollingDeploymentTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingDeploymentTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RollingDeploymentTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_deployment_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_rolling_deployment_template(score: float) -> str:
    """Names the band a rolling deployment template score falls in."""
    if score < 77.4:
        return "low"
    if score < 90.4:
        return "high"
    return "minimal"


def merge_rolling_deployment_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_training_run_agreements_for_template(
    items: list[TieredTrainingRunAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_rolling_deployment_templates_from_agreement(
    items: list[TieredTrainingRunAgreement],
) -> list[RollingDeploymentTemplate]:
    out: list[RollingDeploymentTemplate] = []
    for item in items:
        derived = new_rolling_deployment_template(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_rolling_deployment_template(item: RollingDeploymentTemplate) -> str:
    return lenient_training_run_baseline_bucket(item.measured_value())
