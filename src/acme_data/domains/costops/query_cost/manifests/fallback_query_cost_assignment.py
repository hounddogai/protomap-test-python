"""Fallback query cost assignments: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackQueryCostAssignmentStatus(StrEnum):
    """Where a fallback query cost assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackQueryCostAssignment:
    """A fallback query cost assignment as the query cost team keeps it."""

    code: str
    title: str
    ceiling: float
    active: bool
    minimum: float
    revision: int
    status: FallbackQueryCostAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQueryCostAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackQueryCostAssignmentStatus) -> bool:
        match self.status:
            case FallbackQueryCostAssignmentStatus.CREATED:
                match next_:
                    case FallbackQueryCostAssignmentStatus.PUBLISHED | FallbackQueryCostAssignmentStatus.RETIRED:
                        return True
                return False
            case FallbackQueryCostAssignmentStatus.VALIDATED:
                return next_ == FallbackQueryCostAssignmentStatus.PUBLISHED
            case FallbackQueryCostAssignmentStatus.PUBLISHED:
                match next_:
                    case FallbackQueryCostAssignmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackQueryCostAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback query cost assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.revision) - self.minimum, 2)

    def copy(self) -> FallbackQueryCostAssignment:
        return FallbackQueryCostAssignment(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            active=self.active,
            minimum=self.minimum,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_query_cost_assignment(code: str, title: str) -> FallbackQueryCostAssignment:
    """Starts a fallback query cost assignment in status created."""
    return FallbackQueryCostAssignment(
        code=code,
        title=title,
        ceiling=0.0,
        active=False,
        minimum=0.0,
        revision=0,
        status=FallbackQueryCostAssignmentStatus.CREATED,
    )


class FallbackQueryCostAssignmentRule(Protocol):
    """A rule a fallback query cost assignment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQueryCostAssignment) -> list[str]: ...


@dataclass
class FallbackQueryCostAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: FallbackQueryCostAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackQueryCostAssignmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: FallbackQueryCostAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class FallbackQueryCostAssignmentCeilingRangeRule:
    min: float
    max: float

    def check(self, item: FallbackQueryCostAssignment) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackQueryCostAssignmentRequiredTitleRule:
    message: str

    def check(self, item: FallbackQueryCostAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryCostAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: FallbackQueryCostAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryCostAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: FallbackQueryCostAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryCostAssignmentValidator:
    """Runs every rule of a fallback query cost assignment."""

    rules: list[FallbackQueryCostAssignmentRule]

    def validate(self, item: FallbackQueryCostAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackQueryCostAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQueryCostAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_query_cost_assignment_validator() -> FallbackQueryCostAssignmentValidator:
    return FallbackQueryCostAssignmentValidator(
        rules=[FallbackQueryCostAssignmentCodePrefixRule(prefix="OPS"), FallbackQueryCostAssignmentAllowedTitleRule(allowed=["primary"]), FallbackQueryCostAssignmentCeilingRangeRule(min=2.3, max=2660.6), FallbackQueryCostAssignmentRequiredTitleRule(message="fallback query cost assignment needs an entry"), FallbackQueryCostAssignmentTitleLengthRule(max_length=16), FallbackQueryCostAssignmentCodeLengthRule(max_length=120)],
    )


class FallbackQueryCostAssignmentStore(Protocol):
    """Keeps fallback query cost assignments by code."""

    def find(self, code: str) -> FallbackQueryCostAssignment | None: ...

    def save(self, item: FallbackQueryCostAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQueryCostAssignment]: ...


@dataclass
class MemoryFallbackQueryCostAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQueryCostAssignment]
    order: list[str]

    def find(self, code: str) -> FallbackQueryCostAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQueryCostAssignment) -> None:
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

    def list(self) -> list[FallbackQueryCostAssignment]:
        out: list[FallbackQueryCostAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_query_cost_assignment_store() -> FallbackQueryCostAssignmentStore:
    return MemoryFallbackQueryCostAssignmentStore(items={}, order=[])


@dataclass
class CachedFallbackQueryCostAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQueryCostAssignmentStore
    entries: dict[str, FallbackQueryCostAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQueryCostAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQueryCostAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQueryCostAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQueryCostAssignment]:
        return self.inner.list()


def new_cached_fallback_query_cost_assignment_store(
    inner: MemoryFallbackQueryCostAssignmentStore,
    ttl: int,
    clock: Clock,
) -> FallbackQueryCostAssignmentStore:
    return CachedFallbackQueryCostAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQueryCostAssignmentQuery:
    """Selects fallback query cost assignments. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQueryCostAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQueryCostAssignment]) -> list[FallbackQueryCostAssignment]:
        matched: list[FallbackQueryCostAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_query_cost_assignments(
    store: FallbackQueryCostAssignmentStore,
    query: FallbackQueryCostAssignmentQuery,
) -> list[FallbackQueryCostAssignment]:
    return query.apply(store.list())


class FallbackQueryCostAssignmentModifier(Protocol):
    """One step of the fallback query cost assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackQueryCostAssignment, value: float) -> float: ...


@dataclass
class CapFallbackQueryCostAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackQueryCostAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackQueryCostAssignmentCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: FallbackQueryCostAssignment, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class RoundingFallbackQueryCostAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackQueryCostAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackQueryCostAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackQueryCostAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackQueryCostAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackQueryCostAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackQueryCostAssignmentEngine:
    """Runs the fallback query cost assignment steps in order and keeps a trace of each."""

    steps: list[FallbackQueryCostAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackQueryCostAssignment) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackQueryCostAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_query_cost_assignment_engine() -> FallbackQueryCostAssignmentEngine:
    return FallbackQueryCostAssignmentEngine(
        steps=[CapFallbackQueryCostAssignmentAdjuster(cap=38440.0), FallbackQueryCostAssignmentCeilingOffsetAdjuster(weight=1.83), RoundingFallbackQueryCostAssignmentAdjuster(step=0.25), PercentFallbackQueryCostAssignmentAdjuster(percent=18.4), TieredFallbackQueryCostAssignmentAdjuster(bounds=[667.0, 1336.0, 6475.0, 9529.0], rates=[1.03, 0.86, 0.89, 1.14])],
        trace=[],
        floor=0.7,
        ceiling=85155.6,
    )


@dataclass
class FallbackQueryCostAssignmentView:
    """How screens and exports show a fallback query cost assignment."""

    code: str
    title_text: str
    ceiling_text: str
    active: str
    minimum_text: str
    revision: str
    status_label: str


def to_fallback_query_cost_assignment_view(item: FallbackQueryCostAssignment) -> FallbackQueryCostAssignmentView:
    return FallbackQueryCostAssignmentView(
        code=item.code,
        title_text=item.title,
        ceiling_text=format(item.ceiling, ".2f"),
        active=f"{item.active}",
        minimum_text=format(item.minimum, ".2f"),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_query_cost_assignment_views(
    items: list[FallbackQueryCostAssignment],
) -> list[FallbackQueryCostAssignmentView]:
    views: list[FallbackQueryCostAssignmentView] = []
    for item in items:
        views.append(to_fallback_query_cost_assignment_view(item))
    return views


def sum_fallback_query_cost_assignment_view(view: FallbackQueryCostAssignmentView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_minimum = float(view.minimum_text)
    parsed_revision = int(view.revision)
    return parsed_ceiling + parsed_minimum + float(parsed_revision)


@dataclass
class FallbackQueryCostAssignmentReport:
    """Totals of fallback query cost assignments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_fallback_query_cost_assignment_report(
    title: str,
    items: list[FallbackQueryCostAssignment],
    clock: Clock,
) -> FallbackQueryCostAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackQueryCostAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackQueryCostAssignmentWorkflow:
    """Moves fallback query cost assignments through their life cycle and keeps a journal of what it did."""

    store: FallbackQueryCostAssignmentStore
    validator: FallbackQueryCostAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: FallbackQueryCostAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackQueryCostAssignmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackQueryCostAssignmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost assignment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_fallback_query_cost_assignment_workflow(
    store: FallbackQueryCostAssignmentStore,
    clock: Clock,
) -> FallbackQueryCostAssignmentWorkflow:
    return FallbackQueryCostAssignmentWorkflow(
        store=store,
        validator=default_fallback_query_cost_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_query_cost_assignment_engine(),
    )


def fallback_query_cost_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_fallback_query_cost_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-query-cost-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_fallback_query_cost_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_query_cost_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29483.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29483.0:
            break
        spent += amount
        accepted += 1
    return accepted
