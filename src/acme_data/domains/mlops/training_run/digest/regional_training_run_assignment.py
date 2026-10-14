"""Regional training run assignments: the record, its validation rules, stores, calculation, views, reports, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.variance.pending_feature_view_override import (
    PendingFeatureViewOverride,
    normalize_pending_feature_view_override_code,
)
from acme_data.domains.mlops.rollback.rollback_adjustment.legacy_rollback_manifest import (
    LegacyRollbackManifest,
    legacy_rollback_manifest_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalTrainingRunAssignmentStatus(StrEnum):
    """Where a regional training run assignment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalTrainingRunAssignment:
    """A regional training run assignment. Its code is unique within a tenant."""

    code: str
    label: str
    description: str
    unit: str
    sequence: int
    attempts: int
    status: RegionalTrainingRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTrainingRunAssignmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalTrainingRunAssignmentStatus) -> bool:
        match self.status:
            case RegionalTrainingRunAssignmentStatus.REQUESTED:
                match next_:
                    case RegionalTrainingRunAssignmentStatus.GRANTED | RegionalTrainingRunAssignmentStatus.EXPIRED:
                        return True
                return False
            case RegionalTrainingRunAssignmentStatus.GRANTED:
                match next_:
                    case RegionalTrainingRunAssignmentStatus.REVOKED:
                        return True
                return False
            case RegionalTrainingRunAssignmentStatus.REVOKED:
                match next_:
                    case RegionalTrainingRunAssignmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalTrainingRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional training run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional training run assignment'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.sequence) - float(self.attempts), 2)

    def copy(self) -> RegionalTrainingRunAssignment:
        return RegionalTrainingRunAssignment(
            code=self.code,
            label=self.label,
            description=self.description,
            unit=self.unit,
            sequence=self.sequence,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_training_run_assignment(code: str, label: str) -> RegionalTrainingRunAssignment:
    """Starts a regional training run assignment in status requested."""
    return RegionalTrainingRunAssignment(
        code=code,
        label=label,
        description="",
        unit="",
        sequence=0,
        attempts=0,
        status=RegionalTrainingRunAssignmentStatus.REQUESTED,
    )


class RegionalTrainingRunAssignmentRule(Protocol):
    """A rule a regional training run assignment must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTrainingRunAssignment) -> list[str]: ...


@dataclass
class RegionalTrainingRunAssignmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: RegionalTrainingRunAssignment) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class RegionalTrainingRunAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: RegionalTrainingRunAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTrainingRunAssignmentRequiredUnitRule:
    message: str

    def check(self, item: RegionalTrainingRunAssignment) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTrainingRunAssignmentRequiredCodeRule:
    message: str

    def check(self, item: RegionalTrainingRunAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTrainingRunAssignmentRequiredLabelRule:
    message: str

    def check(self, item: RegionalTrainingRunAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTrainingRunAssignmentDescriptionLengthRule:
    max_length: int

    def check(self, item: RegionalTrainingRunAssignment) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTrainingRunAssignmentValidator:
    """Runs every rule of a regional training run assignment."""

    rules: list[RegionalTrainingRunAssignmentRule]

    def validate(self, item: RegionalTrainingRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalTrainingRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTrainingRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_training_run_assignment_validator() -> RegionalTrainingRunAssignmentValidator:
    return RegionalTrainingRunAssignmentValidator(
        rules=[RegionalTrainingRunAssignmentSequenceRangeRule(min=80, max=255), RegionalTrainingRunAssignmentLabelLengthRule(max_length=120), RegionalTrainingRunAssignmentRequiredUnitRule(message="regional training run assignment needs a value"), RegionalTrainingRunAssignmentRequiredCodeRule(message="regional training run assignment needs a value"), RegionalTrainingRunAssignmentRequiredLabelRule(message="regional training run assignment needs this field"), RegionalTrainingRunAssignmentDescriptionLengthRule(max_length=3600)],
    )


class RegionalTrainingRunAssignmentStore(Protocol):
    """Keeps regional training run assignments by code."""

    def find(self, code: str) -> RegionalTrainingRunAssignment | None: ...

    def save(self, item: RegionalTrainingRunAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTrainingRunAssignment]: ...


@dataclass
class MemoryRegionalTrainingRunAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTrainingRunAssignment]
    order: list[str]

    def find(self, code: str) -> RegionalTrainingRunAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTrainingRunAssignment) -> None:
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

    def list(self) -> list[RegionalTrainingRunAssignment]:
        out: list[RegionalTrainingRunAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_training_run_assignment_store() -> RegionalTrainingRunAssignmentStore:
    return MemoryRegionalTrainingRunAssignmentStore(items={}, order=[])


@dataclass
class CachedRegionalTrainingRunAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTrainingRunAssignmentStore
    entries: dict[str, RegionalTrainingRunAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTrainingRunAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTrainingRunAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTrainingRunAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTrainingRunAssignment]:
        return self.inner.list()


def new_cached_regional_training_run_assignment_store(
    inner: MemoryRegionalTrainingRunAssignmentStore,
    ttl: int,
    clock: Clock,
) -> RegionalTrainingRunAssignmentStore:
    return CachedRegionalTrainingRunAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTrainingRunAssignmentQuery:
    """Selects regional training run assignments. Empty fields match all."""

    unit: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTrainingRunAssignment) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTrainingRunAssignment]) -> list[RegionalTrainingRunAssignment]:
        matched: list[RegionalTrainingRunAssignment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_training_run_assignments(
    store: RegionalTrainingRunAssignmentStore,
    query: RegionalTrainingRunAssignmentQuery,
) -> list[RegionalTrainingRunAssignment]:
    return query.apply(store.list())


class RegionalTrainingRunAssignmentAdjuster(Protocol):
    """One step of the regional training run assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalTrainingRunAssignment, value: float) -> float: ...


@dataclass
class FlaggedRegionalTrainingRunAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalTrainingRunAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRegionalTrainingRunAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalTrainingRunAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitRegionalTrainingRunAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: RegionalTrainingRunAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalTrainingRunAssignmentAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: RegionalTrainingRunAssignment, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class TieredRegionalTrainingRunAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalTrainingRunAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalTrainingRunAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalTrainingRunAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalTrainingRunAssignmentEngine:
    """Runs the regional training run assignment steps in order and keeps a trace of each."""

    steps: list[RegionalTrainingRunAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalTrainingRunAssignment) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalTrainingRunAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_training_run_assignment_engine(flags: Registry) -> RegionalTrainingRunAssignmentEngine:
    return RegionalTrainingRunAssignmentEngine(
        steps=[FlaggedRegionalTrainingRunAssignmentAdjuster(flags=flags, flag="regional-training-run-assignment-weighted", percent=8.8), PercentRegionalTrainingRunAssignmentAdjuster(percent=-19.3), UnitRegionalTrainingRunAssignmentAdjuster(factors={"retail": 1.29, "south": 1.36, "online": 1.28}), RegionalTrainingRunAssignmentAttemptsOffsetAdjuster(weight=0.52), TieredRegionalTrainingRunAssignmentAdjuster(bounds=[1376.0, 8824.0], rates=[1.14, 0.94]), RoundingRegionalTrainingRunAssignmentAdjuster(step=0.5)],
        trace=[],
        floor=3.3,
        ceiling=43525.1,
    )


@dataclass
class RegionalTrainingRunAssignmentView:
    """How screens and exports show a regional training run assignment."""

    code: str
    label: str
    description: str
    unit: str
    sequence: str
    attempts: str
    status_label: str


def to_regional_training_run_assignment_view(
    item: RegionalTrainingRunAssignment,
) -> RegionalTrainingRunAssignmentView:
    return RegionalTrainingRunAssignmentView(
        code=item.code,
        label=item.label,
        description=item.description,
        unit=item.unit,
        sequence=str(item.sequence),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_regional_training_run_assignment_views(
    items: list[RegionalTrainingRunAssignment],
) -> list[RegionalTrainingRunAssignmentView]:
    views: list[RegionalTrainingRunAssignmentView] = []
    for item in items:
        views.append(to_regional_training_run_assignment_view(item))
    return views


def sum_regional_training_run_assignment_view(view: RegionalTrainingRunAssignmentView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_attempts = int(view.attempts)
    return float(parsed_sequence) + float(parsed_attempts)


@dataclass
class RegionalTrainingRunAssignmentReport:
    """Totals of regional training run assignments by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_regional_training_run_assignment_report(
    title: str,
    items: list[RegionalTrainingRunAssignment],
    clock: Clock,
) -> RegionalTrainingRunAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalTrainingRunAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_training_run_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2587.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2587.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_training_run_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-training-run-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_training_run_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_regional_training_run_assignment_code(code: str) -> str:
    """Puts a regional training run assignment code in its canonical RTRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTRA-"):
        return clean
    return f"RTRA-{clean.replace(' ', '-')}"


def summarize_pending_feature_view_overrides_for_assignment(
    items: list[PendingFeatureViewOverride],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_training_run_assignments_from_override(
    items: list[PendingFeatureViewOverride],
) -> list[RegionalTrainingRunAssignment]:
    out: list[RegionalTrainingRunAssignment] = []
    for item in items:
        derived = new_regional_training_run_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_regional_training_run_assignment(item: RegionalTrainingRunAssignment) -> str:
    return normalize_pending_feature_view_override_code(item.code)


def summarize_legacy_rollback_manifests_for_assignment(items: list[LegacyRollbackManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_regional_training_run_assignments_from_manifest(
    items: list[LegacyRollbackManifest],
) -> list[RegionalTrainingRunAssignment]:
    out: list[RegionalTrainingRunAssignment] = []
    for item in items:
        derived = new_regional_training_run_assignment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_regional_training_run_assignment(item: RegionalTrainingRunAssignment) -> float:
    return legacy_rollback_manifest_weight(1, True)
