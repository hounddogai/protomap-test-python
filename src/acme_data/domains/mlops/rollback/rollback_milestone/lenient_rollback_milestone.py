"""Lenient rollback milestones: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.summary.default_deployment_threshold import (
    DefaultDeploymentThreshold,
    default_deployment_threshold_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientRollbackMilestoneStatus(StrEnum):
    """Where a lenient rollback milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientRollbackMilestone:
    """The record of a lenient rollback milestone and its current status."""

    code: str
    label: str
    drift: float
    schema_version: int
    external_ref: str
    column: str
    accuracy: float
    status: LenientRollbackMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRollbackMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientRollbackMilestoneStatus) -> bool:
        match self.status:
            case LenientRollbackMilestoneStatus.NEW:
                match next_:
                    case LenientRollbackMilestoneStatus.DONE | LenientRollbackMilestoneStatus.FAILED:
                        return True
                return False
            case LenientRollbackMilestoneStatus.QUEUED:
                return next_ == LenientRollbackMilestoneStatus.RUNNING or next_ == LenientRollbackMilestoneStatus.DONE
            case LenientRollbackMilestoneStatus.RUNNING:
                match next_:
                    case LenientRollbackMilestoneStatus.DONE:
                        return True
                return False
            case LenientRollbackMilestoneStatus.DONE:
                match next_:
                    case LenientRollbackMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientRollbackMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rollback milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(float(self.schema_version) * self.accuracy, 2)

    def copy(self) -> LenientRollbackMilestone:
        return LenientRollbackMilestone(
            code=self.code,
            label=self.label,
            drift=self.drift,
            schema_version=self.schema_version,
            external_ref=self.external_ref,
            column=self.column,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_rollback_milestone(code: str, label: str) -> LenientRollbackMilestone:
    """Starts a lenient rollback milestone in status new."""
    return LenientRollbackMilestone(
        code=code,
        label=label,
        drift=0.0,
        schema_version=0,
        external_ref="",
        column="",
        accuracy=0.0,
        status=LenientRollbackMilestoneStatus.NEW,
    )


class LenientRollbackMilestoneRule(Protocol):
    """A rule a lenient rollback milestone must pass. Check returns its problems, or none."""

    def check(self, item: LenientRollbackMilestone) -> list[str]: ...


@dataclass
class LenientRollbackMilestoneRequiredColumnRule:
    message: str

    def check(self, item: LenientRollbackMilestone) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRollbackMilestoneSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LenientRollbackMilestone) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class LenientRollbackMilestoneExternalRefLengthRule:
    max_length: int

    def check(self, item: LenientRollbackMilestone) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRollbackMilestoneValidator:
    """Runs every rule of a lenient rollback milestone."""

    rules: list[LenientRollbackMilestoneRule]

    def validate(self, item: LenientRollbackMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRollbackMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRollbackMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rollback_milestone_validator() -> LenientRollbackMilestoneValidator:
    return LenientRollbackMilestoneValidator(
        rules=[LenientRollbackMilestoneRequiredColumnRule(message="lenient rollback milestone needs this field"), LenientRollbackMilestoneSchemaVersionRangeRule(min=255, max=255), LenientRollbackMilestoneExternalRefLengthRule(max_length=64)],
    )


class LenientRollbackMilestoneStore(Protocol):
    """Keeps lenient rollback milestones by code."""

    def find(self, code: str) -> LenientRollbackMilestone | None: ...

    def save(self, item: LenientRollbackMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRollbackMilestone]: ...


@dataclass
class MemoryLenientRollbackMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRollbackMilestone]
    order: list[str]

    def find(self, code: str) -> LenientRollbackMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRollbackMilestone) -> None:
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

    def list(self) -> list[LenientRollbackMilestone]:
        out: list[LenientRollbackMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_rollback_milestone_store() -> LenientRollbackMilestoneStore:
    return MemoryLenientRollbackMilestoneStore(items={}, order=[])


@dataclass
class CachedLenientRollbackMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRollbackMilestoneStore
    entries: dict[str, LenientRollbackMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRollbackMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRollbackMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRollbackMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRollbackMilestone]:
        return self.inner.list()


def new_cached_lenient_rollback_milestone_store(
    inner: MemoryLenientRollbackMilestoneStore,
    ttl: int,
    clock: Clock,
) -> LenientRollbackMilestoneStore:
    return CachedLenientRollbackMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRollbackMilestoneQuery:
    """Selects lenient rollback milestones. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRollbackMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRollbackMilestone]) -> list[LenientRollbackMilestone]:
        matched: list[LenientRollbackMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_rollback_milestones(
    store: LenientRollbackMilestoneStore,
    query: LenientRollbackMilestoneQuery,
) -> list[LenientRollbackMilestone]:
    return query.apply(store.list())


class LenientRollbackMilestoneAdjuster(Protocol):
    """One step of the lenient rollback milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientRollbackMilestone, value: float) -> float: ...


@dataclass
class LabelLenientRollbackMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LenientRollbackMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLenientRollbackMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientRollbackMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLenientRollbackMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientRollbackMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientRollbackMilestoneEngine:
    """Runs the lenient rollback milestone steps in order and keeps a trace of each."""

    steps: list[LenientRollbackMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientRollbackMilestone) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[LenientRollbackMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_rollback_milestone_engine(flags: Registry) -> LenientRollbackMilestoneEngine:
    return LenientRollbackMilestoneEngine(
        steps=[LabelLenientRollbackMilestoneAdjuster(factors={"central": 1.15, "west": 1.07}), CapLenientRollbackMilestoneAdjuster(cap=32363.0), FlaggedLenientRollbackMilestoneAdjuster(flags=flags, flag="lenient-rollback-milestone-primary", percent=1.6)],
        trace=[],
        floor=2.9,
        ceiling=72304.4,
    )


@dataclass
class LenientRollbackMilestoneView:
    """How screens and exports show a lenient rollback milestone."""

    code_text: str
    label_text: str
    drift_text: str
    schema_version: str
    external_ref: str
    column: str
    accuracy_text: str
    status_label: str


def to_lenient_rollback_milestone_view(item: LenientRollbackMilestone) -> LenientRollbackMilestoneView:
    return LenientRollbackMilestoneView(
        code_text=item.code,
        label_text=item.label,
        drift_text=format(item.drift, ".2f"),
        schema_version=str(item.schema_version),
        external_ref=item.external_ref,
        column=item.column,
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_rollback_milestone_views(
    items: list[LenientRollbackMilestone],
) -> list[LenientRollbackMilestoneView]:
    views: list[LenientRollbackMilestoneView] = []
    for item in items:
        views.append(to_lenient_rollback_milestone_view(item))
    return views


def sum_lenient_rollback_milestone_view(view: LenientRollbackMilestoneView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_schema_version = int(view.schema_version)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_drift + float(parsed_schema_version) + parsed_accuracy


@dataclass
class LenientRollbackMilestoneReport:
    """Totals of lenient rollback milestones by label."""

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


def build_lenient_rollback_milestone_report(
    title: str,
    items: list[LenientRollbackMilestone],
    clock: Clock,
) -> LenientRollbackMilestoneReport:
    groups: dict[str, list[LenientRollbackMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientRollbackMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return LenientRollbackMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientRollbackMilestoneCoordinator:
    """Moves lenient rollback milestones through their life cycle and keeps a journal of what it did."""

    store: LenientRollbackMilestoneStore
    validator: LenientRollbackMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: LenientRollbackMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rollback milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientRollbackMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rollback milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientRollbackMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rollback milestone {code} not found")
        result = self.engine.run(item)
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


def new_lenient_rollback_milestone_coordinator(
    store: LenientRollbackMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> LenientRollbackMilestoneCoordinator:
    return LenientRollbackMilestoneCoordinator(
        store=store,
        validator=default_lenient_rollback_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_rollback_milestone_engine(flags),
    )


def merge_lenient_rollback_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_rollback_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_default_deployment_thresholds_for_milestone(
    items: list[DefaultDeploymentThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_lenient_rollback_milestones_from_threshold(
    items: list[DefaultDeploymentThreshold],
) -> list[LenientRollbackMilestone]:
    out: list[LenientRollbackMilestone] = []
    for item in items:
        derived = new_lenient_rollback_milestone(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_lenient_rollback_milestone(item: LenientRollbackMilestone) -> str:
    return default_deployment_threshold_bucket(item.weighted_load())
