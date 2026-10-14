"""Lenient snapshot assignments: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.proposal.adaptive_export_override import (
    adaptive_export_override_bucket,
)
from acme_data.domains.notebooks.export_item.proposal.export_proposal import ExportProposal
from acme_data.domains.notebooks.parameter.parameter_estimate.legacy_parameter_manifest import (
    legacy_parameter_manifest_bucket,
)
from acme_data.domains.notebooks.parameter.parameter_estimate.regional_parameter_estimate import (
    RegionalParameterEstimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LenientSnapshotAssignmentStatus(StrEnum):
    """Where a lenient snapshot assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientSnapshotAssignment:
    """A lenient snapshot assignment. Its code is unique within a tenant."""

    code: str
    label: str
    bytes_scanned: int
    feature_name: str
    region: str
    cost: float
    visible: bool
    reviewer: str
    discount: float
    updated_at: int
    accuracy: float
    status: LenientSnapshotAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSnapshotAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientSnapshotAssignmentStatus) -> bool:
        match self.status:
            case LenientSnapshotAssignmentStatus.OPEN:
                return next_ == LenientSnapshotAssignmentStatus.REOPENED
            case LenientSnapshotAssignmentStatus.IN_REVIEW:
                match next_:
                    case LenientSnapshotAssignmentStatus.REOPENED | LenientSnapshotAssignmentStatus.ARCHIVED:
                        return True
                return False
            case LenientSnapshotAssignmentStatus.RESOLVED:
                match next_:
                    case LenientSnapshotAssignmentStatus.REOPENED | LenientSnapshotAssignmentStatus.ARCHIVED:
                        return True
                return False
            case LenientSnapshotAssignmentStatus.REOPENED:
                match next_:
                    case LenientSnapshotAssignmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientSnapshotAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient snapshot assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'lenient snapshot assignment'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.accuracy * self.discount, 2)

    def copy(self) -> LenientSnapshotAssignment:
        return LenientSnapshotAssignment(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            feature_name=self.feature_name,
            region=self.region,
            cost=self.cost,
            visible=self.visible,
            reviewer=self.reviewer,
            discount=self.discount,
            updated_at=self.updated_at,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_snapshot_assignment(code: str, label: str) -> LenientSnapshotAssignment:
    """Starts a lenient snapshot assignment in status open."""
    return LenientSnapshotAssignment(
        code=code,
        label=label,
        bytes_scanned=0,
        feature_name="",
        region="",
        cost=0.0,
        visible=False,
        reviewer="",
        discount=0.0,
        updated_at=0,
        accuracy=0.0,
        status=LenientSnapshotAssignmentStatus.OPEN,
    )


class LenientSnapshotAssignmentRule(Protocol):
    """A rule a lenient snapshot assignment must pass. Check returns its problems, or none."""

    def check(self, item: LenientSnapshotAssignment) -> list[str]: ...


@dataclass
class LenientSnapshotAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: LenientSnapshotAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSnapshotAssignmentBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: LenientSnapshotAssignment) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class LenientSnapshotAssignmentRequiredLabelRule:
    message: str

    def check(self, item: LenientSnapshotAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSnapshotAssignmentRequiredRegionRule:
    message: str

    def check(self, item: LenientSnapshotAssignment) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSnapshotAssignmentCostRangeRule:
    min: float
    max: float

    def check(self, item: LenientSnapshotAssignment) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class LenientSnapshotAssignmentValidator:
    """Runs every rule of a lenient snapshot assignment."""

    rules: list[LenientSnapshotAssignmentRule]

    def validate(self, item: LenientSnapshotAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientSnapshotAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSnapshotAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_snapshot_assignment_validator() -> LenientSnapshotAssignmentValidator:
    return LenientSnapshotAssignmentValidator(
        rules=[LenientSnapshotAssignmentCodeLengthRule(max_length=1000), LenientSnapshotAssignmentBytesScannedRangeRule(min=16, max=1000), LenientSnapshotAssignmentRequiredLabelRule(message="lenient snapshot assignment needs a value"), LenientSnapshotAssignmentRequiredRegionRule(message="lenient snapshot assignment needs an entry"), LenientSnapshotAssignmentCostRangeRule(min=0.8, max=914.2)],
    )


class LenientSnapshotAssignmentStore(Protocol):
    """Keeps lenient snapshot assignments by code."""

    def find(self, code: str) -> LenientSnapshotAssignment | None: ...

    def save(self, item: LenientSnapshotAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientSnapshotAssignment]: ...


@dataclass
class MemoryLenientSnapshotAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientSnapshotAssignment]
    order: list[str]

    def find(self, code: str) -> LenientSnapshotAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientSnapshotAssignment) -> None:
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

    def list(self) -> list[LenientSnapshotAssignment]:
        out: list[LenientSnapshotAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_snapshot_assignment_store() -> LenientSnapshotAssignmentStore:
    return MemoryLenientSnapshotAssignmentStore(items={}, order=[])


@dataclass
class CachedLenientSnapshotAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientSnapshotAssignmentStore
    entries: dict[str, LenientSnapshotAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientSnapshotAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientSnapshotAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientSnapshotAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientSnapshotAssignment]:
        return self.inner.list()


def new_cached_lenient_snapshot_assignment_store(
    inner: MemoryLenientSnapshotAssignmentStore,
    ttl: int,
    clock: Clock,
) -> LenientSnapshotAssignmentStore:
    return CachedLenientSnapshotAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientSnapshotAssignmentQuery:
    """Selects lenient snapshot assignments. Empty fields match all."""

    region: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientSnapshotAssignment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientSnapshotAssignment]) -> list[LenientSnapshotAssignment]:
        matched: list[LenientSnapshotAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_snapshot_assignments(
    store: LenientSnapshotAssignmentStore,
    query: LenientSnapshotAssignmentQuery,
) -> list[LenientSnapshotAssignment]:
    return query.apply(store.list())


class LenientSnapshotAssignmentFactor(Protocol):
    """One step of the lenient snapshot assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientSnapshotAssignment, value: float) -> float: ...


@dataclass
class FlaggedLenientSnapshotAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientSnapshotAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientSnapshotAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientSnapshotAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLenientSnapshotAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientSnapshotAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientSnapshotAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientSnapshotAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientSnapshotAssignmentEngine:
    """Runs the lenient snapshot assignment steps in order and keeps a trace of each."""

    steps: list[LenientSnapshotAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientSnapshotAssignment) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientSnapshotAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_snapshot_assignment_engine(flags: Registry) -> LenientSnapshotAssignmentEngine:
    return LenientSnapshotAssignmentEngine(
        steps=[FlaggedLenientSnapshotAssignmentAdjuster(flags=flags, flag="lenient-snapshot-assignment-batched", percent=-9.2), RoundingLenientSnapshotAssignmentAdjuster(step=0.25), CapLenientSnapshotAssignmentAdjuster(cap=37938.0), TieredLenientSnapshotAssignmentAdjuster(bounds=[3886.0, 6909.0, 8825.0], rates=[0.91, 1.0, 1.12])],
        trace=[],
        floor=3.1,
        ceiling=54262.9,
    )


@dataclass
class LenientSnapshotAssignmentView:
    """How screens and exports show a lenient snapshot assignment."""

    code: str
    label: str
    bytes_scanned_text: str
    feature_name_text: str
    region: str
    cost: str
    visible_text: str
    reviewer: str
    discount_text: str
    updated_at: str
    accuracy: str
    status_label: str


def to_lenient_snapshot_assignment_view(item: LenientSnapshotAssignment) -> LenientSnapshotAssignmentView:
    return LenientSnapshotAssignmentView(
        code=item.code,
        label=truncate(item.label, 120),
        bytes_scanned_text=str(item.bytes_scanned),
        feature_name_text=truncate(item.feature_name, 80),
        region=truncate(item.region, 80),
        cost=format(item.cost, ".2f"),
        visible_text=f"{item.visible}",
        reviewer=item.reviewer,
        discount_text=format(item.discount, ".2f"),
        updated_at=str(item.updated_at),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_snapshot_assignment_views(
    items: list[LenientSnapshotAssignment],
) -> list[LenientSnapshotAssignmentView]:
    views: list[LenientSnapshotAssignmentView] = []
    for item in items:
        views.append(to_lenient_snapshot_assignment_view(item))
    return views


def sum_lenient_snapshot_assignment_view(view: LenientSnapshotAssignmentView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_cost = float(view.cost)
    parsed_discount = float(view.discount_text)
    return float(parsed_bytes_scanned) + parsed_cost + parsed_discount


@dataclass
class LenientSnapshotAssignmentCoordinator:
    """Moves lenient snapshot assignments through their life cycle and keeps a journal of what it did."""

    store: LenientSnapshotAssignmentStore
    validator: LenientSnapshotAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: LenientSnapshotAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient snapshot assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientSnapshotAssignmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient snapshot assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientSnapshotAssignmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient snapshot assignment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_snapshot_assignment_coordinator(
    store: LenientSnapshotAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> LenientSnapshotAssignmentCoordinator:
    return LenientSnapshotAssignmentCoordinator(
        store=store,
        validator=default_lenient_snapshot_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_snapshot_assignment_engine(flags),
    )


def lenient_snapshot_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def lenient_snapshot_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_snapshot_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_regional_parameter_estimates_for_assignment(
    items: list[RegionalParameterEstimate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_lenient_snapshot_assignments_from_estimate(
    items: list[RegionalParameterEstimate],
) -> list[LenientSnapshotAssignment]:
    out: list[LenientSnapshotAssignment] = []
    for item in items:
        derived = new_lenient_snapshot_assignment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def rank_lenient_snapshot_assignment(item: LenientSnapshotAssignment) -> str:
    return legacy_parameter_manifest_bucket(item.weighted_total())


def summarize_export_proposals_for_assignment(items: list[ExportProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_lenient_snapshot_assignments_from_proposal(
    items: list[ExportProposal],
) -> list[LenientSnapshotAssignment]:
    out: list[LenientSnapshotAssignment] = []
    for item in items:
        derived = new_lenient_snapshot_assignment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_lenient_snapshot_assignment(item: LenientSnapshotAssignment) -> str:
    return adaptive_export_override_bucket(item.weighted_total())
