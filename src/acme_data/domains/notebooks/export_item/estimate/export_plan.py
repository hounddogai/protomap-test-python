"""Export plans: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.assignment.pending_notebook_slot import PendingNotebookSlot
from acme_data.domains.notebooks.notebook.assignment.primary_notebook_assignment import (
    primary_notebook_assignment_bucket,
)
from acme_data.domains.notebooks.parameter.adaptive_parameter_score.default_parameter_template import (
    DefaultParameterTemplate,
)
from acme_data.domains.notebooks.parameter.adaptive_parameter_score.parameter_snapshot import (
    classify_parameter_snapshot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportPlanStatus(StrEnum):
    """Where a export plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExportPlan:
    """A export plan. Its code is unique within a tenant."""

    code: str
    title: str
    label: str
    pinned: bool
    contact_email: str
    channel: str
    amount: float
    status: ExportPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExportPlanStatus) -> bool:
        match self.status:
            case ExportPlanStatus.PROPOSED:
                return next_ == ExportPlanStatus.APPROVED
            case ExportPlanStatus.APPROVED:
                match next_:
                    case ExportPlanStatus.REJECTED | ExportPlanStatus.WITHDRAWN:
                        return True
                return False
            case ExportPlanStatus.REJECTED:
                return next_ == ExportPlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: ExportPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> ExportPlan:
        return ExportPlan(
            code=self.code,
            title=self.title,
            label=self.label,
            pinned=self.pinned,
            contact_email=self.contact_email,
            channel=self.channel,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_export_plan(code: str, title: str) -> ExportPlan:
    """Starts a export plan in status proposed."""
    return ExportPlan(
        code=code,
        title=title,
        label="",
        pinned=False,
        contact_email="",
        channel="",
        amount=0.0,
        status=ExportPlanStatus.PROPOSED,
    )


class ExportPlanRule(Protocol):
    """A rule a export plan must pass. Check returns its problems, or none."""

    def check(self, item: ExportPlan) -> list[str]: ...


@dataclass
class ExportPlanContactEmailLengthRule:
    max_length: int

    def check(self, item: ExportPlan) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportPlanPinnedGuardRule:
    limit: float

    def check(self, item: ExportPlan) -> list[str]:
        if item.pinned and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ExportPlanRequiredContactEmailRule:
    message: str

    def check(self, item: ExportPlan) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportPlanRequiredTitleRule:
    message: str

    def check(self, item: ExportPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportPlanRequiredLabelRule:
    message: str

    def check(self, item: ExportPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportPlanValidator:
    """Runs every rule of a export plan."""

    rules: list[ExportPlanRule]

    def validate(self, item: ExportPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_plan_validator() -> ExportPlanValidator:
    return ExportPlanValidator(
        rules=[ExportPlanContactEmailLengthRule(max_length=3600), ExportPlanPinnedGuardRule(limit=8.0), ExportPlanRequiredContactEmailRule(message="export plan needs an entry"), ExportPlanRequiredTitleRule(message="export plan needs this field"), ExportPlanRequiredLabelRule(message="export plan needs an entry")],
    )


class ExportPlanStore(Protocol):
    """Keeps export plans by code."""

    def find(self, code: str) -> ExportPlan | None: ...

    def save(self, item: ExportPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportPlan]: ...


@dataclass
class MemoryExportPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportPlan]
    order: list[str]

    def find(self, code: str) -> ExportPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportPlan) -> None:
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

    def list(self) -> list[ExportPlan]:
        out: list[ExportPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_plan_store() -> ExportPlanStore:
    return MemoryExportPlanStore(items={}, order=[])


@dataclass
class CachedExportPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportPlanStore
    entries: dict[str, ExportPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportPlan]:
        return self.inner.list()


def new_cached_export_plan_store(inner: MemoryExportPlanStore, ttl: int, clock: Clock) -> ExportPlanStore:
    return CachedExportPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportPlanQuery:
    """Selects export plans. Empty fields match all."""

    channel: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportPlan) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportPlan]) -> list[ExportPlan]:
        matched: list[ExportPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_plans(store: ExportPlanStore, query: ExportPlanQuery) -> list[ExportPlan]:
    return query.apply(store.list())


class ExportPlanAdjuster(Protocol):
    """One step of the export plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportPlan, value: float) -> float: ...


@dataclass
class MinimumExportPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExportPlanAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: ExportPlan, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class RoundingExportPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExportPlanEngine:
    """Runs the export plan steps in order and keeps a trace of each."""

    steps: list[ExportPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportPlan) -> float:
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

    def evaluate_all(self, items: list[ExportPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_plan_engine() -> ExportPlanEngine:
    return ExportPlanEngine(
        steps=[MinimumExportPlanAdjuster(minimum=6.4), ExportPlanAmountOffsetAdjuster(weight=0.81), RoundingExportPlanAdjuster(step=0.5)],
        trace=[],
        floor=4.7,
        ceiling=83550.1,
    )


@dataclass
class ExportPlanView:
    """How screens and exports show a export plan."""

    code: str
    title: str
    label_text: str
    pinned: str
    contact_email: str
    channel: str
    amount: str
    status_label: str


def to_export_plan_view(item: ExportPlan) -> ExportPlanView:
    return ExportPlanView(
        code=item.code,
        title=item.title,
        label_text=item.label,
        pinned=f"{item.pinned}",
        contact_email=item.contact_email,
        channel=item.channel,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_export_plan_views(items: list[ExportPlan]) -> list[ExportPlanView]:
    views: list[ExportPlanView] = []
    for item in items:
        views.append(to_export_plan_view(item))
    return views


def sum_export_plan_view(view: ExportPlanView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class ExportPlanReport:
    """Totals of export plans by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_export_plan_report(title: str, items: list[ExportPlan], clock: Clock) -> ExportPlanReport:
    groups: dict[str, list[ExportPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExportPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ExportPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportPlanCoordinator:
    """Moves export plans through their life cycle and keeps a journal of what it did."""

    store: ExportPlanStore
    validator: ExportPlanValidator
    clock: Clock
    journal: list[str]
    engine: ExportPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportPlanStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportPlanStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export plan {code} not found")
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


def new_export_plan_coordinator(store: ExportPlanStore, clock: Clock) -> ExportPlanCoordinator:
    return ExportPlanCoordinator(
        store=store,
        validator=default_export_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_export_plan_engine(),
    )


def export_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_export_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def export_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36370.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36370.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_parameter_templates_for_plan(items: list[DefaultParameterTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_export_plans_from_template(items: list[DefaultParameterTemplate]) -> list[ExportPlan]:
    out: list[ExportPlan] = []
    for item in items:
        derived = new_export_plan(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_export_plan(item: ExportPlan) -> str:
    return classify_parameter_snapshot(item.measured_value())


def summarize_pending_notebook_slots_for_plan(items: list[PendingNotebookSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_export_plans_from_slot(items: list[PendingNotebookSlot]) -> list[ExportPlan]:
    out: list[ExportPlan] = []
    for item in items:
        derived = new_export_plan(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_export_plan(item: ExportPlan) -> str:
    return primary_notebook_assignment_bucket(item.measured_value())
