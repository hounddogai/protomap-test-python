"""Purpose budgets: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeBudgetStatus(StrEnum):
    """Where a purpose budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposeBudget:
    """The record of a purpose budget and its current status."""

    code: str
    title: str
    checksum: str
    attempts: int
    job_id: str
    null_ratio: float
    margin: float
    expires_at: int
    starts_at: int
    score: float
    minimum: float
    status: PurposeBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposeBudgetStatus) -> bool:
        match self.status:
            case PurposeBudgetStatus.OPEN:
                match next_:
                    case PurposeBudgetStatus.ARCHIVED:
                        return True
                return False
            case PurposeBudgetStatus.IN_REVIEW:
                return next_ == PurposeBudgetStatus.RESOLVED or next_ == PurposeBudgetStatus.REOPENED
            case PurposeBudgetStatus.RESOLVED:
                return next_ == PurposeBudgetStatus.REOPENED or next_ == PurposeBudgetStatus.ARCHIVED
            case PurposeBudgetStatus.REOPENED:
                match next_:
                    case PurposeBudgetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'purpose budget'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.attempts) * float(self.starts_at), 2)

    def copy(self) -> PurposeBudget:
        return PurposeBudget(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            attempts=self.attempts,
            job_id=self.job_id,
            null_ratio=self.null_ratio,
            margin=self.margin,
            expires_at=self.expires_at,
            starts_at=self.starts_at,
            score=self.score,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_purpose_budget(code: str, title: str) -> PurposeBudget:
    """Starts a purpose budget in status open."""
    return PurposeBudget(
        code=code,
        title=title,
        checksum="",
        attempts=0,
        job_id="",
        null_ratio=0.0,
        margin=0.0,
        expires_at=0,
        starts_at=0,
        score=0.0,
        minimum=0.0,
        status=PurposeBudgetStatus.OPEN,
    )


class PurposeBudgetRule(Protocol):
    """A rule a purpose budget must pass. Check returns its problems, or none."""

    def check(self, item: PurposeBudget) -> list[str]: ...


@dataclass
class PurposeBudgetAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: PurposeBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is expired"]
        return []


@dataclass
class PurposeBudgetRequiredChecksumRule:
    message: str

    def check(self, item: PurposeBudget) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeBudgetRequiredCodeRule:
    message: str

    def check(self, item: PurposeBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeBudgetValidator:
    """Runs every rule of a purpose budget."""

    rules: list[PurposeBudgetRule]

    def validate(self, item: PurposeBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_budget_validator() -> PurposeBudgetValidator:
    return PurposeBudgetValidator(
        rules=[PurposeBudgetAllowedJobIdRule(allowed=["seasonal", "lenient"]), PurposeBudgetRequiredChecksumRule(message="purpose budget needs an entry"), PurposeBudgetRequiredCodeRule(message="purpose budget needs an entry")],
    )


class PurposeBudgetStore(Protocol):
    """Keeps purpose budgets by code."""

    def find(self, code: str) -> PurposeBudget | None: ...

    def save(self, item: PurposeBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeBudget]: ...


@dataclass
class MemoryPurposeBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeBudget]
    order: list[str]

    def find(self, code: str) -> PurposeBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeBudget) -> None:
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

    def list(self) -> list[PurposeBudget]:
        out: list[PurposeBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_budget_store() -> PurposeBudgetStore:
    return MemoryPurposeBudgetStore(items={}, order=[])


@dataclass
class CachedPurposeBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeBudgetStore
    entries: dict[str, PurposeBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeBudget]:
        return self.inner.list()


def new_cached_purpose_budget_store(inner: MemoryPurposeBudgetStore, ttl: int, clock: Clock) -> PurposeBudgetStore:
    return CachedPurposeBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeBudgetQuery:
    """Selects purpose budgets. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeBudget]) -> list[PurposeBudget]:
        matched: list[PurposeBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_budgets(store: PurposeBudgetStore, query: PurposeBudgetQuery) -> list[PurposeBudget]:
    return query.apply(store.list())


class PurposeBudgetModifier(Protocol):
    """One step of the purpose budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeBudget, value: float) -> float: ...


@dataclass
class TieredPurposeBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPurposeBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PurposeBudgetStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: PurposeBudget, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class PurposeBudgetEngine:
    """Runs the purpose budget steps in order and keeps a trace of each."""

    steps: list[PurposeBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PurposeBudget) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_purpose_budget_engine() -> PurposeBudgetEngine:
    return PurposeBudgetEngine(
        steps=[TieredPurposeBudgetAdjuster(bounds=[280.0, 2142.0, 9196.0], rates=[1.04, 0.83, 1.01]), CapPurposeBudgetAdjuster(cap=48045.0), PurposeBudgetStartsAtOffsetAdjuster(weight=0.6)],
        trace=[],
        floor=1.2,
        ceiling=66542.7,
    )


@dataclass
class PurposeBudgetView:
    """How screens and exports show a purpose budget."""

    code: str
    title: str
    checksum: str
    attempts_text: str
    job_id: str
    null_ratio_text: str
    margin: str
    expires_at_text: str
    starts_at: str
    score: str
    minimum: str
    status_label: str


def to_purpose_budget_view(item: PurposeBudget) -> PurposeBudgetView:
    return PurposeBudgetView(
        code=truncate(item.code, 120),
        title=item.title,
        checksum=item.checksum,
        attempts_text=str(item.attempts),
        job_id=truncate(item.job_id, 120),
        null_ratio_text=format(item.null_ratio, ".2f"),
        margin=format(item.margin, ".2f"),
        expires_at_text=str(item.expires_at),
        starts_at=str(item.starts_at),
        score=format(item.score, ".2f"),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_budget_views(items: list[PurposeBudget]) -> list[PurposeBudgetView]:
    views: list[PurposeBudgetView] = []
    for item in items:
        views.append(to_purpose_budget_view(item))
    return views


def sum_purpose_budget_view(view: PurposeBudgetView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_margin = float(view.margin)
    return float(parsed_attempts) + parsed_null_ratio + parsed_margin


@dataclass
class PurposeBudgetReport:
    """Totals of purpose budgets by title."""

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


def build_purpose_budget_report(title: str, items: list[PurposeBudget], clock: Clock) -> PurposeBudgetReport:
    groups: dict[str, list[PurposeBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return PurposeBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PurposeBudgetManager:
    """Moves purpose budgets through their life cycle and keeps a journal of what it did."""

    store: PurposeBudgetStore
    validator: PurposeBudgetValidator
    clock: Clock
    journal: list[str]
    engine: PurposeBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeBudgetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeBudgetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose budget {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_purpose_budget_manager(store: PurposeBudgetStore, clock: Clock) -> PurposeBudgetManager:
    return PurposeBudgetManager(
        store=store,
        validator=default_purpose_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_budget_engine(),
    )


def merge_purpose_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_purpose_budget_code(code: str) -> str:
    """Puts a purpose budget code in its canonical PB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PB-"):
        return clean
    return f"PB-{clean.replace(' ', '-')}"


def purpose_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def purpose_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
