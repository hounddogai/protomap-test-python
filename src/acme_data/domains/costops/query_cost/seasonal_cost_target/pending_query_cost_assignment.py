"""Pending query cost assignments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingQueryCostAssignmentStatus(StrEnum):
    """Where a pending query cost assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingQueryCostAssignment:
    """A pending query cost assignment as the query cost team keeps it."""

    code: str
    label: str
    ends_at: int
    title: str
    floor_value: float
    summary: str
    status: PendingQueryCostAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryCostAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingQueryCostAssignmentStatus) -> bool:
        match self.status:
            case PendingQueryCostAssignmentStatus.PROPOSED:
                return next_ == PendingQueryCostAssignmentStatus.WITHDRAWN
            case PendingQueryCostAssignmentStatus.APPROVED:
                match next_:
                    case PendingQueryCostAssignmentStatus.REJECTED:
                        return True
                return False
            case PendingQueryCostAssignmentStatus.REJECTED:
                match next_:
                    case PendingQueryCostAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingQueryCostAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query cost assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(self.floor_value - float(self.ends_at), 2)

    def copy(self) -> PendingQueryCostAssignment:
        return PendingQueryCostAssignment(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            title=self.title,
            floor_value=self.floor_value,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_query_cost_assignment(code: str, label: str) -> PendingQueryCostAssignment:
    """Starts a pending query cost assignment in status proposed."""
    return PendingQueryCostAssignment(
        code=code,
        label=label,
        ends_at=0,
        title="",
        floor_value=0.0,
        summary="",
        status=PendingQueryCostAssignmentStatus.PROPOSED,
    )


class PendingQueryCostAssignmentRule(Protocol):
    """A rule a pending query cost assignment must pass. Check returns its problems, or none."""

    def check(self, item: PendingQueryCostAssignment) -> list[str]: ...


@dataclass
class PendingQueryCostAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: PendingQueryCostAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryCostAssignmentRequiredLabelRule:
    message: str

    def check(self, item: PendingQueryCostAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryCostAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: PendingQueryCostAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingQueryCostAssignmentSummaryLengthRule:
    max_length: int

    def check(self, item: PendingQueryCostAssignment) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryCostAssignmentRequiredCodeRule:
    message: str

    def check(self, item: PendingQueryCostAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryCostAssignmentRequiredTitleRule:
    message: str

    def check(self, item: PendingQueryCostAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryCostAssignmentValidator:
    """Runs every rule of a pending query cost assignment."""

    rules: list[PendingQueryCostAssignmentRule]

    def validate(self, item: PendingQueryCostAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingQueryCostAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQueryCostAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_query_cost_assignment_validator() -> PendingQueryCostAssignmentValidator:
    return PendingQueryCostAssignmentValidator(
        rules=[PendingQueryCostAssignmentCodeLengthRule(max_length=86400), PendingQueryCostAssignmentRequiredLabelRule(message="pending query cost assignment needs this field"), PendingQueryCostAssignmentCodePrefixRule(prefix="X"), PendingQueryCostAssignmentSummaryLengthRule(max_length=1000), PendingQueryCostAssignmentRequiredCodeRule(message="pending query cost assignment needs a value"), PendingQueryCostAssignmentRequiredTitleRule(message="pending query cost assignment needs this field")],
    )


class PendingQueryCostAssignmentStore(Protocol):
    """Keeps pending query cost assignments by code."""

    def find(self, code: str) -> PendingQueryCostAssignment | None: ...

    def save(self, item: PendingQueryCostAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryCostAssignment]: ...


@dataclass
class MemoryPendingQueryCostAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryCostAssignment]
    order: list[str]

    def find(self, code: str) -> PendingQueryCostAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryCostAssignment) -> None:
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

    def list(self) -> list[PendingQueryCostAssignment]:
        out: list[PendingQueryCostAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_cost_assignment_store() -> PendingQueryCostAssignmentStore:
    return MemoryPendingQueryCostAssignmentStore(items={}, order=[])


@dataclass
class CachedPendingQueryCostAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryCostAssignmentStore
    entries: dict[str, PendingQueryCostAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryCostAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryCostAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryCostAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryCostAssignment]:
        return self.inner.list()


def new_cached_pending_query_cost_assignment_store(
    inner: MemoryPendingQueryCostAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryCostAssignmentStore:
    return CachedPendingQueryCostAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryCostAssignmentQuery:
    """Selects pending query cost assignments. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryCostAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryCostAssignment]) -> list[PendingQueryCostAssignment]:
        matched: list[PendingQueryCostAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_cost_assignments(
    store: PendingQueryCostAssignmentStore,
    query: PendingQueryCostAssignmentQuery,
) -> list[PendingQueryCostAssignment]:
    return query.apply(store.list())


class PendingQueryCostAssignmentModifier(Protocol):
    """One step of the pending query cost assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQueryCostAssignment, value: float) -> float: ...


@dataclass
class MinimumPendingQueryCostAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingQueryCostAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPendingQueryCostAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingQueryCostAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingQueryCostAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingQueryCostAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingQueryCostAssignmentEngine:
    """Runs the pending query cost assignment steps in order and keeps a trace of each."""

    steps: list[PendingQueryCostAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingQueryCostAssignment) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingQueryCostAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_query_cost_assignment_engine() -> PendingQueryCostAssignmentEngine:
    return PendingQueryCostAssignmentEngine(
        steps=[MinimumPendingQueryCostAssignmentAdjuster(minimum=32.6), PercentPendingQueryCostAssignmentAdjuster(percent=-13.5), RoundingPendingQueryCostAssignmentAdjuster(step=0.05)],
        trace=[],
        floor=1.6,
        ceiling=5266.2,
    )


@dataclass
class PendingQueryCostAssignmentView:
    """How screens and exports show a pending query cost assignment."""

    code_text: str
    label_text: str
    ends_at_text: str
    title: str
    floor_value: str
    summary: str
    status_label: str


def to_pending_query_cost_assignment_view(item: PendingQueryCostAssignment) -> PendingQueryCostAssignmentView:
    return PendingQueryCostAssignmentView(
        code_text=item.code,
        label_text=item.label,
        ends_at_text=str(item.ends_at),
        title=item.title,
        floor_value=format(item.floor_value, ".2f"),
        summary=truncate(item.summary, 80),
        status_label=f"{item.status}".upper(),
    )


def to_pending_query_cost_assignment_views(
    items: list[PendingQueryCostAssignment],
) -> list[PendingQueryCostAssignmentView]:
    views: list[PendingQueryCostAssignmentView] = []
    for item in items:
        views.append(to_pending_query_cost_assignment_view(item))
    return views


def sum_pending_query_cost_assignment_view(view: PendingQueryCostAssignmentView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_ends_at) + parsed_floor_value


@dataclass
class PendingQueryCostAssignmentReport:
    """Totals of pending query cost assignments by label."""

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


def build_pending_query_cost_assignment_report(
    title: str,
    items: list[PendingQueryCostAssignment],
    clock: Clock,
) -> PendingQueryCostAssignmentReport:
    groups: dict[str, list[PendingQueryCostAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingQueryCostAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return PendingQueryCostAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingQueryCostAssignmentWorkflow:
    """Moves pending query cost assignments through their life cycle and keeps a journal of what it did."""

    store: PendingQueryCostAssignmentStore
    validator: PendingQueryCostAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: PendingQueryCostAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query cost assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingQueryCostAssignmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query cost assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingQueryCostAssignmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query cost assignment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_query_cost_assignment_workflow(
    store: PendingQueryCostAssignmentStore,
    clock: Clock,
) -> PendingQueryCostAssignmentWorkflow:
    return PendingQueryCostAssignmentWorkflow(
        store=store,
        validator=default_pending_query_cost_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_query_cost_assignment_engine(),
    )


def pending_query_cost_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_query_cost_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-query-cost-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_query_cost_assignment(score: float) -> str:
    """Names the band a pending query cost assignment score falls in."""
    if score < 8.3:
        return "ok"
    if score < 40.5:
        return "watch"
    if score < 42.9:
        return "minimal"
    return "low"
