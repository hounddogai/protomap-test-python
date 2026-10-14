"""Legacy feature view assignments: the record, its validation rules, stores, calculation, views, reports, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.policy.default_deployment_policy import DefaultDeploymentPolicy
from acme_data.domains.mlops.deployment.policy.regional_deployment_allocation import (
    classify_regional_deployment_allocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyFeatureViewAssignmentStatus(StrEnum):
    """Where a legacy feature view assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyFeatureViewAssignment:
    """One legacy feature view assignment, with what the planners need to act on it."""

    code: str
    label: str
    segment: str
    attempts: int
    contact_email: str
    status: LegacyFeatureViewAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyFeatureViewAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyFeatureViewAssignmentStatus) -> bool:
        match self.status:
            case LegacyFeatureViewAssignmentStatus.PROPOSED:
                match next_:
                    case LegacyFeatureViewAssignmentStatus.APPROVED:
                        return True
                return False
            case LegacyFeatureViewAssignmentStatus.APPROVED:
                match next_:
                    case LegacyFeatureViewAssignmentStatus.REJECTED:
                        return True
                return False
            case LegacyFeatureViewAssignmentStatus.REJECTED:
                return next_ == LegacyFeatureViewAssignmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyFeatureViewAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy feature view assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> LegacyFeatureViewAssignment:
        return LegacyFeatureViewAssignment(
            code=self.code,
            label=self.label,
            segment=self.segment,
            attempts=self.attempts,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_feature_view_assignment(code: str, label: str) -> LegacyFeatureViewAssignment:
    """Starts a legacy feature view assignment in status proposed."""
    return LegacyFeatureViewAssignment(
        code=code,
        label=label,
        segment="",
        attempts=0,
        contact_email="",
        status=LegacyFeatureViewAssignmentStatus.PROPOSED,
    )


class LegacyFeatureViewAssignmentRule(Protocol):
    """A rule a legacy feature view assignment must pass. Check returns its problems, or none."""

    def check(self, item: LegacyFeatureViewAssignment) -> list[str]: ...


@dataclass
class LegacyFeatureViewAssignmentSegmentLengthRule:
    max_length: int

    def check(self, item: LegacyFeatureViewAssignment) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyFeatureViewAssignmentRequiredSegmentRule:
    message: str

    def check(self, item: LegacyFeatureViewAssignment) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyFeatureViewAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: LegacyFeatureViewAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyFeatureViewAssignmentValidator:
    """Runs every rule of a legacy feature view assignment."""

    rules: list[LegacyFeatureViewAssignmentRule]

    def validate(self, item: LegacyFeatureViewAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyFeatureViewAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyFeatureViewAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_feature_view_assignment_validator() -> LegacyFeatureViewAssignmentValidator:
    return LegacyFeatureViewAssignmentValidator(
        rules=[LegacyFeatureViewAssignmentSegmentLengthRule(max_length=1000), LegacyFeatureViewAssignmentRequiredSegmentRule(message="legacy feature view assignment needs a value"), LegacyFeatureViewAssignmentCodePrefixRule(prefix="X")],
    )


class LegacyFeatureViewAssignmentStore(Protocol):
    """Keeps legacy feature view assignments by code."""

    def find(self, code: str) -> LegacyFeatureViewAssignment | None: ...

    def save(self, item: LegacyFeatureViewAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyFeatureViewAssignment]: ...


@dataclass
class MemoryLegacyFeatureViewAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyFeatureViewAssignment]
    order: list[str]

    def find(self, code: str) -> LegacyFeatureViewAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyFeatureViewAssignment) -> None:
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

    def list(self) -> list[LegacyFeatureViewAssignment]:
        out: list[LegacyFeatureViewAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_feature_view_assignment_store() -> LegacyFeatureViewAssignmentStore:
    return MemoryLegacyFeatureViewAssignmentStore(items={}, order=[])


@dataclass
class CachedLegacyFeatureViewAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyFeatureViewAssignmentStore
    entries: dict[str, LegacyFeatureViewAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyFeatureViewAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyFeatureViewAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyFeatureViewAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyFeatureViewAssignment]:
        return self.inner.list()


def new_cached_legacy_feature_view_assignment_store(
    inner: MemoryLegacyFeatureViewAssignmentStore,
    ttl: int,
    clock: Clock,
) -> LegacyFeatureViewAssignmentStore:
    return CachedLegacyFeatureViewAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyFeatureViewAssignmentQuery:
    """Selects legacy feature view assignments. Empty fields match all."""

    segment: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyFeatureViewAssignment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyFeatureViewAssignment]) -> list[LegacyFeatureViewAssignment]:
        matched: list[LegacyFeatureViewAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_feature_view_assignments(
    store: LegacyFeatureViewAssignmentStore,
    query: LegacyFeatureViewAssignmentQuery,
) -> list[LegacyFeatureViewAssignment]:
    return query.apply(store.list())


class LegacyFeatureViewAssignmentAdjuster(Protocol):
    """One step of the legacy feature view assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyFeatureViewAssignment, value: float) -> float: ...


@dataclass
class PercentLegacyFeatureViewAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyFeatureViewAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyFeatureViewAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyFeatureViewAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLegacyFeatureViewAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyFeatureViewAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyFeatureViewAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyFeatureViewAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyFeatureViewAssignmentAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: LegacyFeatureViewAssignment, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class MinimumLegacyFeatureViewAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyFeatureViewAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyFeatureViewAssignmentEngine:
    """Runs the legacy feature view assignment steps in order and keeps a trace of each."""

    steps: list[LegacyFeatureViewAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyFeatureViewAssignment) -> float:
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

    def evaluate_all(self, items: list[LegacyFeatureViewAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_feature_view_assignment_engine() -> LegacyFeatureViewAssignmentEngine:
    return LegacyFeatureViewAssignmentEngine(
        steps=[PercentLegacyFeatureViewAssignmentAdjuster(percent=21.3), RoundingLegacyFeatureViewAssignmentAdjuster(step=0.1), CapLegacyFeatureViewAssignmentAdjuster(cap=45731.0), TieredLegacyFeatureViewAssignmentAdjuster(bounds=[1854.0, 4243.0], rates=[1.14, 0.99]), LegacyFeatureViewAssignmentAttemptsOffsetAdjuster(weight=1.85), MinimumLegacyFeatureViewAssignmentAdjuster(minimum=5.9)],
        trace=[],
        floor=0.1,
        ceiling=16239.9,
    )


@dataclass
class LegacyFeatureViewAssignmentView:
    """How screens and exports show a legacy feature view assignment."""

    code: str
    label: str
    segment: str
    attempts: str
    contact_email: str
    status_label: str


def to_legacy_feature_view_assignment_view(item: LegacyFeatureViewAssignment) -> LegacyFeatureViewAssignmentView:
    return LegacyFeatureViewAssignmentView(
        code=item.code,
        label=truncate(item.label, 64),
        segment=item.segment,
        attempts=str(item.attempts),
        contact_email=truncate(item.contact_email, 64),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_feature_view_assignment_views(
    items: list[LegacyFeatureViewAssignment],
) -> list[LegacyFeatureViewAssignmentView]:
    views: list[LegacyFeatureViewAssignmentView] = []
    for item in items:
        views.append(to_legacy_feature_view_assignment_view(item))
    return views


def sum_legacy_feature_view_assignment_view(view: LegacyFeatureViewAssignmentView) -> float:
    parsed_attempts = int(view.attempts)
    return float(parsed_attempts)


@dataclass
class LegacyFeatureViewAssignmentReport:
    """Totals of legacy feature view assignments by segment."""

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


def build_legacy_feature_view_assignment_report(
    title: str,
    items: list[LegacyFeatureViewAssignment],
    clock: Clock,
) -> LegacyFeatureViewAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyFeatureViewAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_legacy_feature_view_assignment(score: float) -> str:
    """Names the band a legacy feature view assignment score falls in."""
    if score < 50.1:
        return "minimal"
    if score < 57.7:
        return "low"
    if score < 81.3:
        return "high"
    return "medium"


def merge_legacy_feature_view_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_feature_view_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_legacy_feature_view_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-feature-view-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_deployment_policies_for_assignment(items: list[DefaultDeploymentPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_legacy_feature_view_assignments_from_policy(
    items: list[DefaultDeploymentPolicy],
) -> list[LegacyFeatureViewAssignment]:
    out: list[LegacyFeatureViewAssignment] = []
    for item in items:
        derived = new_legacy_feature_view_assignment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def rank_legacy_feature_view_assignment(item: LegacyFeatureViewAssignment) -> str:
    return classify_regional_deployment_allocation(item.measured_value())
