"""Scheduled experiment groups: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.guardrail_batch.fallback_guardrail_template import (
    FallbackGuardrailTemplate,
)
from acme_data.domains.experimentation.guardrail.guardrail_batch.legacy_guardrail_group import (
    legacy_guardrail_group_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledExperimentGroupStatus(StrEnum):
    """Where a scheduled experiment group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledExperimentGroup:
    """A scheduled experiment group as the experiment team keeps it."""

    code: str
    name: str
    ends_at: int
    updated_at: int
    accuracy: float
    batch_size: int
    cost: float
    status: ScheduledExperimentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExperimentGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExperimentGroupStatus) -> bool:
        match self.status:
            case ScheduledExperimentGroupStatus.PLANNED:
                match next_:
                    case ScheduledExperimentGroupStatus.SCHEDULED | ScheduledExperimentGroupStatus.COMPLETED:
                        return True
                return False
            case ScheduledExperimentGroupStatus.SCHEDULED:
                match next_:
                    case ScheduledExperimentGroupStatus.IN_PROGRESS:
                        return True
                return False
            case ScheduledExperimentGroupStatus.IN_PROGRESS:
                return next_ == ScheduledExperimentGroupStatus.CANCELLED
            case ScheduledExperimentGroupStatus.COMPLETED:
                match next_:
                    case ScheduledExperimentGroupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledExperimentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled experiment group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(self.accuracy - float(self.updated_at), 2)

    def copy(self) -> ScheduledExperimentGroup:
        return ScheduledExperimentGroup(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            updated_at=self.updated_at,
            accuracy=self.accuracy,
            batch_size=self.batch_size,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_experiment_group(code: str, name: str) -> ScheduledExperimentGroup:
    """Starts a scheduled experiment group in status planned."""
    return ScheduledExperimentGroup(
        code=code,
        name=name,
        ends_at=0,
        updated_at=0,
        accuracy=0.0,
        batch_size=0,
        cost=0.0,
        status=ScheduledExperimentGroupStatus.PLANNED,
    )


class ScheduledExperimentGroupRule(Protocol):
    """A rule a scheduled experiment group must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExperimentGroup) -> list[str]: ...


@dataclass
class ScheduledExperimentGroupCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledExperimentGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledExperimentGroupBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledExperimentGroup) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ScheduledExperimentGroupEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledExperimentGroup) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledExperimentGroupValidator:
    """Runs every rule of a scheduled experiment group."""

    rules: list[ScheduledExperimentGroupRule]

    def validate(self, item: ScheduledExperimentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledExperimentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExperimentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_experiment_group_validator() -> ScheduledExperimentGroupValidator:
    return ScheduledExperimentGroupValidator(
        rules=[ScheduledExperimentGroupCodePrefixRule(prefix="Q"), ScheduledExperimentGroupBatchSizeRangeRule(min=80, max=3600), ScheduledExperimentGroupEndsAtRangeRule(min=255, max=255)],
    )


class ScheduledExperimentGroupStore(Protocol):
    """Keeps scheduled experiment groups by code."""

    def find(self, code: str) -> ScheduledExperimentGroup | None: ...

    def save(self, item: ScheduledExperimentGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExperimentGroup]: ...


@dataclass
class MemoryScheduledExperimentGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExperimentGroup]
    order: list[str]

    def find(self, code: str) -> ScheduledExperimentGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExperimentGroup) -> None:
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

    def list(self) -> list[ScheduledExperimentGroup]:
        out: list[ScheduledExperimentGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_experiment_group_store() -> ScheduledExperimentGroupStore:
    return MemoryScheduledExperimentGroupStore(items={}, order=[])


@dataclass
class CachedScheduledExperimentGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExperimentGroupStore
    entries: dict[str, ScheduledExperimentGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExperimentGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExperimentGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExperimentGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExperimentGroup]:
        return self.inner.list()


def new_cached_scheduled_experiment_group_store(
    inner: MemoryScheduledExperimentGroupStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExperimentGroupStore:
    return CachedScheduledExperimentGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExperimentGroupQuery:
    """Selects scheduled experiment groups. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExperimentGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExperimentGroup]) -> list[ScheduledExperimentGroup]:
        matched: list[ScheduledExperimentGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_experiment_groups(
    store: ScheduledExperimentGroupStore,
    query: ScheduledExperimentGroupQuery,
) -> list[ScheduledExperimentGroup]:
    return query.apply(store.list())


@dataclass
class ScheduledExperimentGroupView:
    """How screens and exports show a scheduled experiment group."""

    code: str
    name_text: str
    ends_at: str
    updated_at: str
    accuracy_text: str
    batch_size: str
    cost: str
    status_label: str


def to_scheduled_experiment_group_view(item: ScheduledExperimentGroup) -> ScheduledExperimentGroupView:
    return ScheduledExperimentGroupView(
        code=truncate(item.code, 64),
        name_text=item.name,
        ends_at=str(item.ends_at),
        updated_at=str(item.updated_at),
        accuracy_text=format(item.accuracy, ".2f"),
        batch_size=str(item.batch_size),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_experiment_group_views(
    items: list[ScheduledExperimentGroup],
) -> list[ScheduledExperimentGroupView]:
    views: list[ScheduledExperimentGroupView] = []
    for item in items:
        views.append(to_scheduled_experiment_group_view(item))
    return views


def sum_scheduled_experiment_group_view(view: ScheduledExperimentGroupView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_updated_at = int(view.updated_at)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_ends_at) + float(parsed_updated_at) + parsed_accuracy


@dataclass
class ScheduledExperimentGroupReport:
    """Totals of scheduled experiment groups by name."""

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


def build_scheduled_experiment_group_report(
    title: str,
    items: list[ScheduledExperimentGroup],
    clock: Clock,
) -> ScheduledExperimentGroupReport:
    groups: dict[str, list[ScheduledExperimentGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledExperimentGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return ScheduledExperimentGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_experiment_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54449.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54449.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_experiment_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_scheduled_experiment_group_code(code: str) -> str:
    """Puts a scheduled experiment group code in its canonical SEG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEG-"):
        return clean
    return f"SEG-{clean.replace(' ', '-')}"


def probe_scheduled_experiment_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-experiment-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_fallback_guardrail_templates_for_group(items: list[FallbackGuardrailTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_experiment_groups_from_template(
    items: list[FallbackGuardrailTemplate],
) -> list[ScheduledExperimentGroup]:
    out: list[ScheduledExperimentGroup] = []
    for item in items:
        derived = new_scheduled_experiment_group(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_scheduled_experiment_group(item: ScheduledExperimentGroup) -> str:
    return legacy_guardrail_group_bucket(item.net_volume())
