"""Export proposals: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.segment.adaptive_snapshot_tier import classify_adaptive_snapshot_tier
from acme_data.domains.notebooks.snapshot.segment.default_snapshot_assignment import DefaultSnapshotAssignment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportProposalStatus(StrEnum):
    """Where a export proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExportProposal:
    """The record of a export proposal and its current status."""

    code: str
    name: str
    attempts: int
    batch_size: int
    freshness_hours: int
    ratio: float
    margin: float
    maximum: float
    label: str
    notes: str
    status: ExportProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExportProposalStatus) -> bool:
        match self.status:
            case ExportProposalStatus.IDLE:
                return next_ == ExportProposalStatus.WARMING or next_ == ExportProposalStatus.STOPPED
            case ExportProposalStatus.WARMING:
                match next_:
                    case ExportProposalStatus.READY | ExportProposalStatus.DRAINING:
                        return True
                return False
            case ExportProposalStatus.READY:
                match next_:
                    case ExportProposalStatus.STOPPED:
                        return True
                return False
            case ExportProposalStatus.DRAINING:
                match next_:
                    case ExportProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_total(self) -> float:
        return round(float(self.attempts) * self.ratio, 2)

    def copy(self) -> ExportProposal:
        return ExportProposal(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            batch_size=self.batch_size,
            freshness_hours=self.freshness_hours,
            ratio=self.ratio,
            margin=self.margin,
            maximum=self.maximum,
            label=self.label,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_export_proposal(code: str, name: str) -> ExportProposal:
    """Starts a export proposal in status idle."""
    return ExportProposal(
        code=code,
        name=name,
        attempts=0,
        batch_size=0,
        freshness_hours=0,
        ratio=0.0,
        margin=0.0,
        maximum=0.0,
        label="",
        notes="",
        status=ExportProposalStatus.IDLE,
    )


class ExportProposalRule(Protocol):
    """A rule a export proposal must pass. Check returns its problems, or none."""

    def check(self, item: ExportProposal) -> list[str]: ...


@dataclass
class ExportProposalFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ExportProposal) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ExportProposalAllowedNameRule:
    allowed: list[str]

    def check(self, item: ExportProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class ExportProposalNotesLengthRule:
    max_length: int

    def check(self, item: ExportProposal) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportProposalNameLengthRule:
    max_length: int

    def check(self, item: ExportProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportProposalValidator:
    """Runs every rule of a export proposal."""

    rules: list[ExportProposalRule]

    def validate(self, item: ExportProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_proposal_validator() -> ExportProposalValidator:
    return ExportProposalValidator(
        rules=[ExportProposalFreshnessHoursRangeRule(min=1000, max=86400), ExportProposalAllowedNameRule(allowed=["scheduled", "pending", "legacy"]), ExportProposalNotesLengthRule(max_length=120), ExportProposalNameLengthRule(max_length=80)],
    )


class ExportProposalStore(Protocol):
    """Keeps export proposals by code."""

    def find(self, code: str) -> ExportProposal | None: ...

    def save(self, item: ExportProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportProposal]: ...


@dataclass
class MemoryExportProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportProposal]
    order: list[str]

    def find(self, code: str) -> ExportProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportProposal) -> None:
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

    def list(self) -> list[ExportProposal]:
        out: list[ExportProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_proposal_store() -> ExportProposalStore:
    return MemoryExportProposalStore(items={}, order=[])


@dataclass
class CachedExportProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportProposalStore
    entries: dict[str, ExportProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportProposal]:
        return self.inner.list()


def new_cached_export_proposal_store(
    inner: MemoryExportProposalStore,
    ttl: int,
    clock: Clock,
) -> ExportProposalStore:
    return CachedExportProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportProposalQuery:
    """Selects export proposals. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportProposal]) -> list[ExportProposal]:
        matched: list[ExportProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_proposals(store: ExportProposalStore, query: ExportProposalQuery) -> list[ExportProposal]:
    return query.apply(store.list())


class ExportProposalModifier(Protocol):
    """One step of the export proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportProposal, value: float) -> float: ...


@dataclass
class TieredExportProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingExportProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameExportProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ExportProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExportProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExportProposalEngine:
    """Runs the export proposal steps in order and keeps a trace of each."""

    steps: list[ExportProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportProposal) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[ExportProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_proposal_engine() -> ExportProposalEngine:
    return ExportProposalEngine(
        steps=[TieredExportProposalAdjuster(bounds=[1038.0, 4762.0], rates=[0.82, 0.93]), RoundingExportProposalAdjuster(step=0.1), NameExportProposalAdjuster(factors={"south": 1.32}), MinimumExportProposalAdjuster(minimum=3.1)],
        trace=[],
        floor=2.5,
        ceiling=89310.4,
    )


@dataclass
class ExportProposalView:
    """How screens and exports show a export proposal."""

    code: str
    name_text: str
    attempts_text: str
    batch_size: str
    freshness_hours: str
    ratio: str
    margin: str
    maximum: str
    label_text: str
    notes: str
    status_label: str


def to_export_proposal_view(item: ExportProposal) -> ExportProposalView:
    return ExportProposalView(
        code=truncate(item.code, 64),
        name_text=item.name,
        attempts_text=str(item.attempts),
        batch_size=str(item.batch_size),
        freshness_hours=str(item.freshness_hours),
        ratio=format(item.ratio, ".2f"),
        margin=format(item.margin, ".2f"),
        maximum=format(item.maximum, ".2f"),
        label_text=item.label,
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_export_proposal_views(items: list[ExportProposal]) -> list[ExportProposalView]:
    views: list[ExportProposalView] = []
    for item in items:
        views.append(to_export_proposal_view(item))
    return views


def sum_export_proposal_view(view: ExportProposalView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_batch_size = int(view.batch_size)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_attempts) + float(parsed_batch_size) + float(parsed_freshness_hours)


@dataclass
class ExportProposalReport:
    """Totals of export proposals by name."""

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


def build_export_proposal_report(title: str, items: list[ExportProposal], clock: Clock) -> ExportProposalReport:
    groups: dict[str, list[ExportProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExportProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return ExportProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportProposalDesk:
    """Moves export proposals through their life cycle and keeps a journal of what it did."""

    store: ExportProposalStore
    validator: ExportProposalValidator
    clock: Clock
    journal: list[str]
    engine: ExportProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportProposalStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportProposalStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export proposal {code} not found")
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


def new_export_proposal_desk(store: ExportProposalStore, clock: Clock) -> ExportProposalDesk:
    return ExportProposalDesk(
        store=store,
        validator=default_export_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_export_proposal_engine(),
    )


def export_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_export_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def export_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_default_snapshot_assignments_for_proposal(items: list[DefaultSnapshotAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_export_proposals_from_assignment(items: list[DefaultSnapshotAssignment]) -> list[ExportProposal]:
    out: list[ExportProposal] = []
    for item in items:
        derived = new_export_proposal(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_export_proposal(item: ExportProposal) -> str:
    return classify_adaptive_snapshot_tier(item.adjusted_total())
