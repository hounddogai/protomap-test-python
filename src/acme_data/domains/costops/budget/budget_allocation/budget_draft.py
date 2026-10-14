"""Budget drafts: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.bundle.query_cost_agreement import QueryCostAgreement
from acme_data.domains.costops.query_cost.bundle.regional_query_cost_bundle import regional_query_cost_bundle_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetDraftStatus(StrEnum):
    """Where a budget draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BudgetDraft:
    """A budget draft as the budget team keeps it."""

    code: str
    label: str
    row_count: int
    rate: float
    accuracy: float
    owner_id: str
    status: BudgetDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BudgetDraftStatus) -> bool:
        match self.status:
            case BudgetDraftStatus.DRAFT:
                match next_:
                    case BudgetDraftStatus.PENDING:
                        return True
                return False
            case BudgetDraftStatus.PENDING:
                return next_ == BudgetDraftStatus.CLOSED
            case BudgetDraftStatus.ACTIVE:
                match next_:
                    case BudgetDraftStatus.CLOSED:
                        return True
                return False
            case BudgetDraftStatus.SUSPENDED:
                return next_ == BudgetDraftStatus.CLOSED
        return False

    def move_to(self, next_: BudgetDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'budget draft'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.row_count) - self.accuracy, 2)

    def copy(self) -> BudgetDraft:
        return BudgetDraft(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            rate=self.rate,
            accuracy=self.accuracy,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_budget_draft(code: str, label: str) -> BudgetDraft:
    """Starts a budget draft in status draft."""
    return BudgetDraft(
        code=code,
        label=label,
        row_count=0,
        rate=0.0,
        accuracy=0.0,
        owner_id="",
        status=BudgetDraftStatus.DRAFT,
    )


class BudgetDraftRule(Protocol):
    """A rule a budget draft must pass. Check returns its problems, or none."""

    def check(self, item: BudgetDraft) -> list[str]: ...


@dataclass
class BudgetDraftLabelLengthRule:
    max_length: int

    def check(self, item: BudgetDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetDraftRequiredLabelRule:
    message: str

    def check(self, item: BudgetDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetDraftRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BudgetDraft) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class BudgetDraftValidator:
    """Runs every rule of a budget draft."""

    rules: list[BudgetDraftRule]

    def validate(self, item: BudgetDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_draft_validator() -> BudgetDraftValidator:
    return BudgetDraftValidator(
        rules=[BudgetDraftLabelLengthRule(max_length=16), BudgetDraftRequiredLabelRule(message="budget draft needs a value"), BudgetDraftRowCountRangeRule(min=255, max=1000)],
    )


class BudgetDraftStore(Protocol):
    """Keeps budget drafts by code."""

    def find(self, code: str) -> BudgetDraft | None: ...

    def save(self, item: BudgetDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetDraft]: ...


@dataclass
class MemoryBudgetDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetDraft]
    order: list[str]

    def find(self, code: str) -> BudgetDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetDraft) -> None:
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

    def list(self) -> list[BudgetDraft]:
        out: list[BudgetDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_draft_store() -> BudgetDraftStore:
    return MemoryBudgetDraftStore(items={}, order=[])


@dataclass
class CachedBudgetDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetDraftStore
    entries: dict[str, BudgetDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetDraft]:
        return self.inner.list()


def new_cached_budget_draft_store(inner: MemoryBudgetDraftStore, ttl: int, clock: Clock) -> BudgetDraftStore:
    return CachedBudgetDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetDraftQuery:
    """Selects budget drafts. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetDraft]) -> list[BudgetDraft]:
        matched: list[BudgetDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_drafts(store: BudgetDraftStore, query: BudgetDraftQuery) -> list[BudgetDraft]:
    return query.apply(store.list())


class BudgetDraftFactor(Protocol):
    """One step of the budget draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetDraft, value: float) -> float: ...


@dataclass
class RoundingBudgetDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBudgetDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBudgetDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelBudgetDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BudgetDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BudgetDraftRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: BudgetDraft, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class BudgetDraftEngine:
    """Runs the budget draft steps in order and keeps a trace of each."""

    steps: list[BudgetDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BudgetDraft) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[BudgetDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_budget_draft_engine() -> BudgetDraftEngine:
    return BudgetDraftEngine(
        steps=[RoundingBudgetDraftAdjuster(step=1.0), MinimumBudgetDraftAdjuster(minimum=2.6), CapBudgetDraftAdjuster(cap=45814.0), LabelBudgetDraftAdjuster(factors={"north": 0.73, "west": 1.14}), BudgetDraftRowCountOffsetAdjuster(weight=1.42)],
        trace=[],
        floor=1.6,
        ceiling=8950.7,
    )


@dataclass
class BudgetDraftView:
    """How screens and exports show a budget draft."""

    code: str
    label: str
    row_count: str
    rate: str
    accuracy: str
    owner_id_text: str
    status_label: str


def to_budget_draft_view(item: BudgetDraft) -> BudgetDraftView:
    return BudgetDraftView(
        code=truncate(item.code, 40),
        label=item.label,
        row_count=str(item.row_count),
        rate=format(item.rate, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        owner_id_text=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_budget_draft_views(items: list[BudgetDraft]) -> list[BudgetDraftView]:
    views: list[BudgetDraftView] = []
    for item in items:
        views.append(to_budget_draft_view(item))
    return views


def sum_budget_draft_view(view: BudgetDraftView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_rate = float(view.rate)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_row_count) + parsed_rate + parsed_accuracy


@dataclass
class BudgetDraftReport:
    """Totals of budget drafts by label."""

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


def build_budget_draft_report(title: str, items: list[BudgetDraft], clock: Clock) -> BudgetDraftReport:
    groups: dict[str, list[BudgetDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BudgetDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return BudgetDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BudgetDraftDesk:
    """Moves budget drafts through their life cycle and keeps a journal of what it did."""

    store: BudgetDraftStore
    validator: BudgetDraftValidator
    clock: Clock
    journal: list[str]
    engine: BudgetDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetDraftStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetDraftStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_budget_draft_desk(store: BudgetDraftStore, clock: Clock) -> BudgetDraftDesk:
    return BudgetDraftDesk(
        store=store,
        validator=default_budget_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_budget_draft_engine(),
    )


def classify_budget_draft(score: float) -> str:
    """Names the band a budget draft score falls in."""
    if score < 19.0:
        return "watch"
    if score < 30.2:
        return "high"
    if score < 46.5:
        return "elevated"
    if score < 92.6:
        return "ok"
    return "minimal"


def budget_draft_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def budget_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 961.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 961.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_query_cost_agreements_for_draft(items: list[QueryCostAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_budget_drafts_from_agreement(items: list[QueryCostAgreement]) -> list[BudgetDraft]:
    out: list[BudgetDraft] = []
    for item in items:
        derived = new_budget_draft(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def project_budget_draft(item: BudgetDraft) -> str:
    return regional_query_cost_bundle_bucket(item.adjusted_exposure())
