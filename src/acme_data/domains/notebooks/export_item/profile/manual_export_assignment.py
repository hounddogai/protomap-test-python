"""Manual export assignments: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.manifests.manual_parameter_audit import ManualParameterAudit
from acme_data.domains.notebooks.parameter.manifests.parameter_manifest import normalize_parameter_manifest_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualExportAssignmentStatus(StrEnum):
    """Where a manual export assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualExportAssignment:
    """The record of a manual export assignment and its current status."""

    code: str
    label: str
    quantity: int
    batch_size: int
    timezone: str
    ceiling: float
    version: int
    visible: bool
    budget: float
    priority: int
    status: ManualExportAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExportAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualExportAssignmentStatus) -> bool:
        match self.status:
            case ManualExportAssignmentStatus.PROPOSED:
                match next_:
                    case ManualExportAssignmentStatus.APPROVED:
                        return True
                return False
            case ManualExportAssignmentStatus.APPROVED:
                return next_ == ManualExportAssignmentStatus.WITHDRAWN
            case ManualExportAssignmentStatus.REJECTED:
                match next_:
                    case ManualExportAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualExportAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual export assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_volume(self) -> float:
        return round(float(self.version) + float(self.quantity), 2)

    def copy(self) -> ManualExportAssignment:
        return ManualExportAssignment(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            batch_size=self.batch_size,
            timezone=self.timezone,
            ceiling=self.ceiling,
            version=self.version,
            visible=self.visible,
            budget=self.budget,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_export_assignment(code: str, label: str) -> ManualExportAssignment:
    """Starts a manual export assignment in status proposed."""
    return ManualExportAssignment(
        code=code,
        label=label,
        quantity=0,
        batch_size=0,
        timezone="",
        ceiling=0.0,
        version=0,
        visible=False,
        budget=0.0,
        priority=0,
        status=ManualExportAssignmentStatus.PROPOSED,
    )


class ManualExportAssignmentRule(Protocol):
    """A rule a manual export assignment must pass. Check returns its problems, or none."""

    def check(self, item: ManualExportAssignment) -> list[str]: ...


@dataclass
class ManualExportAssignmentVisibleGuardRule:
    limit: int

    def check(self, item: ManualExportAssignment) -> list[str]:
        if item.visible and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while visible"]
        return []


@dataclass
class ManualExportAssignmentCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ManualExportAssignment) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ManualExportAssignmentBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ManualExportAssignment) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualExportAssignmentTimezoneLengthRule:
    max_length: int

    def check(self, item: ManualExportAssignment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExportAssignmentRequiredTimezoneRule:
    message: str

    def check(self, item: ManualExportAssignment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExportAssignmentValidator:
    """Runs every rule of a manual export assignment."""

    rules: list[ManualExportAssignmentRule]

    def validate(self, item: ManualExportAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualExportAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualExportAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_export_assignment_validator() -> ManualExportAssignmentValidator:
    return ManualExportAssignmentValidator(
        rules=[ManualExportAssignmentVisibleGuardRule(limit=86400), ManualExportAssignmentCeilingRangeRule(min=2.7, max=1690.4), ManualExportAssignmentBatchSizeRangeRule(min=3600, max=86400), ManualExportAssignmentTimezoneLengthRule(max_length=80), ManualExportAssignmentRequiredTimezoneRule(message="manual export assignment needs a value")],
    )


class ManualExportAssignmentStore(Protocol):
    """Keeps manual export assignments by code."""

    def find(self, code: str) -> ManualExportAssignment | None: ...

    def save(self, item: ManualExportAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExportAssignment]: ...


@dataclass
class MemoryManualExportAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExportAssignment]
    order: list[str]

    def find(self, code: str) -> ManualExportAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExportAssignment) -> None:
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

    def list(self) -> list[ManualExportAssignment]:
        out: list[ManualExportAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_export_assignment_store() -> ManualExportAssignmentStore:
    return MemoryManualExportAssignmentStore(items={}, order=[])


@dataclass
class CachedManualExportAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExportAssignmentStore
    entries: dict[str, ManualExportAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExportAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExportAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExportAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExportAssignment]:
        return self.inner.list()


def new_cached_manual_export_assignment_store(
    inner: MemoryManualExportAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ManualExportAssignmentStore:
    return CachedManualExportAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExportAssignmentQuery:
    """Selects manual export assignments. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExportAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExportAssignment]) -> list[ManualExportAssignment]:
        matched: list[ManualExportAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_export_assignments(
    store: ManualExportAssignmentStore,
    query: ManualExportAssignmentQuery,
) -> list[ManualExportAssignment]:
    return query.apply(store.list())


class ManualExportAssignmentModifier(Protocol):
    """One step of the manual export assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualExportAssignment, value: float) -> float: ...


@dataclass
class LabelManualExportAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualExportAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualExportAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualExportAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualExportAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualExportAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualExportAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualExportAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualExportAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualExportAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualExportAssignmentEngine:
    """Runs the manual export assignment steps in order and keeps a trace of each."""

    steps: list[ManualExportAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualExportAssignment) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualExportAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_export_assignment_engine(flags: Registry) -> ManualExportAssignmentEngine:
    return ManualExportAssignmentEngine(
        steps=[LabelManualExportAssignmentAdjuster(factors={"east": 1.32, "north": 0.79, "online": 1.05}), FlaggedManualExportAssignmentAdjuster(flags=flags, flag="manual-export-assignment-primary", percent=-8.1), PercentManualExportAssignmentAdjuster(percent=-10.1), MinimumManualExportAssignmentAdjuster(minimum=43.9), TieredManualExportAssignmentAdjuster(bounds=[470.0, 5367.0, 9082.0], rates=[0.92, 1.08, 1.08])],
        trace=[],
        floor=3.8,
        ceiling=39353.5,
    )


@dataclass
class ManualExportAssignmentReport:
    """Totals of manual export assignments by label."""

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


def build_manual_export_assignment_report(
    title: str,
    items: list[ManualExportAssignment],
    clock: Clock,
) -> ManualExportAssignmentReport:
    groups: dict[str, list[ManualExportAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualExportAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return ManualExportAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualExportAssignmentWorkflow:
    """Moves manual export assignments through their life cycle and keeps a journal of what it did."""

    store: ManualExportAssignmentStore
    validator: ManualExportAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: ManualExportAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual export assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualExportAssignmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual export assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualExportAssignmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual export assignment {code} not found")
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


def new_manual_export_assignment_workflow(
    store: ManualExportAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> ManualExportAssignmentWorkflow:
    return ManualExportAssignmentWorkflow(
        store=store,
        validator=default_manual_export_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_export_assignment_engine(flags),
    )


def manual_export_assignment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_manual_export_assignment_code(code: str) -> str:
    """Puts a manual export assignment code in its canonical MEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MEA-"):
        return clean
    return f"MEA-{clean.replace(' ', '-')}"


def summarize_manual_parameter_audits_for_assignment(items: list[ManualParameterAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_export_assignments_from_audit(items: list[ManualParameterAudit]) -> list[ManualExportAssignment]:
    out: list[ManualExportAssignment] = []
    for item in items:
        derived = new_manual_export_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_manual_export_assignment(item: ManualExportAssignment) -> str:
    return normalize_parameter_manifest_code(item.code)
