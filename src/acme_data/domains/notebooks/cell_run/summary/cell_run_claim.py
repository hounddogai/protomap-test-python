"""Cell run claims: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CellRunClaimStatus(StrEnum):
    """Where a cell run claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CellRunClaim:
    """A cell run claim. Its code is unique within a tenant."""

    code: str
    title: str
    amount: float
    attempts: int
    name: str
    budget: float
    source: str
    tags: list[str]
    feature_name: str
    floor_value: float
    pinned: bool
    status: CellRunClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CellRunClaimStatus) -> bool:
        match self.status:
            case CellRunClaimStatus.NEW:
                return next_ == CellRunClaimStatus.DONE or next_ == CellRunClaimStatus.FAILED
            case CellRunClaimStatus.QUEUED:
                match next_:
                    case CellRunClaimStatus.RUNNING | CellRunClaimStatus.FAILED:
                        return True
                return False
            case CellRunClaimStatus.RUNNING:
                return next_ == CellRunClaimStatus.FAILED
            case CellRunClaimStatus.DONE:
                return next_ == CellRunClaimStatus.FAILED
        return False

    def move_to(self, next_: CellRunClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(self.amount * self.budget, 2)

    def copy(self) -> CellRunClaim:
        return CellRunClaim(
            code=self.code,
            title=self.title,
            amount=self.amount,
            attempts=self.attempts,
            name=self.name,
            budget=self.budget,
            source=self.source,
            tags=self.tags,
            feature_name=self.feature_name,
            floor_value=self.floor_value,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cell_run_claim(code: str, title: str) -> CellRunClaim:
    """Starts a cell run claim in status new."""
    return CellRunClaim(
        code=code,
        title=title,
        amount=0.0,
        attempts=0,
        name="",
        budget=0.0,
        source="",
        tags=[],
        feature_name="",
        floor_value=0.0,
        pinned=False,
        status=CellRunClaimStatus.NEW,
    )


class CellRunClaimRule(Protocol):
    """A rule a cell run claim must pass. Check returns its problems, or none."""

    def check(self, item: CellRunClaim) -> list[str]: ...


@dataclass
class CellRunClaimFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CellRunClaim) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunClaimPinnedGuardRule:
    limit: float

    def check(self, item: CellRunClaim) -> list[str]:
        if item.pinned and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CellRunClaimAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CellRunClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class CellRunClaimValidator:
    """Runs every rule of a cell run claim."""

    rules: list[CellRunClaimRule]

    def validate(self, item: CellRunClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_claim_validator() -> CellRunClaimValidator:
    return CellRunClaimValidator(
        rules=[CellRunClaimFloorValueRangeRule(min=4.9, max=106.3), CellRunClaimPinnedGuardRule(limit=7.5), CellRunClaimAllowedTitleRule(allowed=["weighted", "tiered"])],
    )


class CellRunClaimStore(Protocol):
    """Keeps cell run claims by code."""

    def find(self, code: str) -> CellRunClaim | None: ...

    def save(self, item: CellRunClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunClaim]: ...


@dataclass
class MemoryCellRunClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunClaim]
    order: list[str]

    def find(self, code: str) -> CellRunClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunClaim) -> None:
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

    def list(self) -> list[CellRunClaim]:
        out: list[CellRunClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_claim_store() -> CellRunClaimStore:
    return MemoryCellRunClaimStore(items={}, order=[])


@dataclass
class CachedCellRunClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunClaimStore
    entries: dict[str, CellRunClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunClaim]:
        return self.inner.list()


def new_cached_cell_run_claim_store(inner: MemoryCellRunClaimStore, ttl: int, clock: Clock) -> CellRunClaimStore:
    return CachedCellRunClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunClaimQuery:
    """Selects cell run claims. Empty fields match all."""

    source: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunClaim) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunClaim]) -> list[CellRunClaim]:
        matched: list[CellRunClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_claims(store: CellRunClaimStore, query: CellRunClaimQuery) -> list[CellRunClaim]:
    return query.apply(store.list())


class CellRunClaimAdjuster(Protocol):
    """One step of the cell run claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunClaim, value: float) -> float: ...


@dataclass
class TieredCellRunClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CellRunClaimBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: CellRunClaim, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class MinimumCellRunClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCellRunClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CellRunClaimEngine:
    """Runs the cell run claim steps in order and keeps a trace of each."""

    steps: list[CellRunClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunClaim) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_claim_engine() -> CellRunClaimEngine:
    return CellRunClaimEngine(
        steps=[TieredCellRunClaimAdjuster(bounds=[9020.0, 9051.0], rates=[1.0, 0.83]), CellRunClaimBudgetOffsetAdjuster(weight=1.78), MinimumCellRunClaimAdjuster(minimum=37.6), RoundingCellRunClaimAdjuster(step=0.25)],
        trace=[],
        floor=2.0,
        ceiling=93716.8,
    )


@dataclass
class CellRunClaimView:
    """How screens and exports show a cell run claim."""

    code_text: str
    title_text: str
    amount: str
    attempts: str
    name: str
    budget_text: str
    source_text: str
    feature_name_text: str
    floor_value: str
    pinned_text: str
    status_label: str


def to_cell_run_claim_view(item: CellRunClaim) -> CellRunClaimView:
    return CellRunClaimView(
        code_text=item.code,
        title_text=truncate(item.title, 120),
        amount=format(item.amount, ".2f"),
        attempts=str(item.attempts),
        name=item.name,
        budget_text=format(item.budget, ".2f"),
        source_text=truncate(item.source, 64),
        feature_name_text=item.feature_name,
        floor_value=format(item.floor_value, ".2f"),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_claim_views(items: list[CellRunClaim]) -> list[CellRunClaimView]:
    views: list[CellRunClaimView] = []
    for item in items:
        views.append(to_cell_run_claim_view(item))
    return views


def sum_cell_run_claim_view(view: CellRunClaimView) -> float:
    parsed_amount = float(view.amount)
    parsed_attempts = int(view.attempts)
    parsed_budget = float(view.budget_text)
    return parsed_amount + float(parsed_attempts) + parsed_budget


@dataclass
class CellRunClaimReport:
    """Totals of cell run claims by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_cell_run_claim_report(title: str, items: list[CellRunClaim], clock: Clock) -> CellRunClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return CellRunClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def cell_run_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7222.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7222.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_cell_run_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
