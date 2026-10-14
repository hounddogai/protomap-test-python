"""Lenient consent budgets: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientConsentBudgetStatus(StrEnum):
    """Where a lenient consent budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientConsentBudget:
    """A lenient consent budget as the consent team keeps it."""

    code: str
    name: str
    timezone: str
    row_count: int
    segment: str
    expires_at: int
    starts_at: int
    floor_value: float
    archived: bool
    reviewer: str
    checksum: str
    status: LenientConsentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConsentBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientConsentBudgetStatus) -> bool:
        match self.status:
            case LenientConsentBudgetStatus.IDLE:
                return next_ == LenientConsentBudgetStatus.READY
            case LenientConsentBudgetStatus.WARMING:
                match next_:
                    case LenientConsentBudgetStatus.READY:
                        return True
                return False
            case LenientConsentBudgetStatus.READY:
                match next_:
                    case LenientConsentBudgetStatus.DRAINING:
                        return True
                return False
            case LenientConsentBudgetStatus.DRAINING:
                return next_ == LenientConsentBudgetStatus.STOPPED
        return False

    def move_to(self, next_: LenientConsentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient consent budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(float(self.expires_at) * float(self.starts_at), 2)

    def copy(self) -> LenientConsentBudget:
        return LenientConsentBudget(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            row_count=self.row_count,
            segment=self.segment,
            expires_at=self.expires_at,
            starts_at=self.starts_at,
            floor_value=self.floor_value,
            archived=self.archived,
            reviewer=self.reviewer,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_consent_budget(code: str, name: str) -> LenientConsentBudget:
    """Starts a lenient consent budget in status idle."""
    return LenientConsentBudget(
        code=code,
        name=name,
        timezone="",
        row_count=0,
        segment="",
        expires_at=0,
        starts_at=0,
        floor_value=0.0,
        archived=False,
        reviewer="",
        checksum="",
        status=LenientConsentBudgetStatus.IDLE,
    )


class LenientConsentBudgetRule(Protocol):
    """A rule a lenient consent budget must pass. Check returns its problems, or none."""

    def check(self, item: LenientConsentBudget) -> list[str]: ...


@dataclass
class LenientConsentBudgetRequiredCodeRule:
    message: str

    def check(self, item: LenientConsentBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConsentBudgetRequiredNameRule:
    message: str

    def check(self, item: LenientConsentBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConsentBudgetNameLengthRule:
    max_length: int

    def check(self, item: LenientConsentBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientConsentBudgetStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientConsentBudget) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientConsentBudgetRequiredSegmentRule:
    message: str

    def check(self, item: LenientConsentBudget) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConsentBudgetValidator:
    """Runs every rule of a lenient consent budget."""

    rules: list[LenientConsentBudgetRule]

    def validate(self, item: LenientConsentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientConsentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientConsentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_consent_budget_validator() -> LenientConsentBudgetValidator:
    return LenientConsentBudgetValidator(
        rules=[LenientConsentBudgetRequiredCodeRule(message="lenient consent budget needs this field"), LenientConsentBudgetRequiredNameRule(message="lenient consent budget needs a value"), LenientConsentBudgetNameLengthRule(max_length=120), LenientConsentBudgetStartsAtRangeRule(min=3600, max=3600), LenientConsentBudgetRequiredSegmentRule(message="lenient consent budget needs a value")],
    )


class LenientConsentBudgetStore(Protocol):
    """Keeps lenient consent budgets by code."""

    def find(self, code: str) -> LenientConsentBudget | None: ...

    def save(self, item: LenientConsentBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientConsentBudget]: ...


@dataclass
class MemoryLenientConsentBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientConsentBudget]
    order: list[str]

    def find(self, code: str) -> LenientConsentBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientConsentBudget) -> None:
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

    def list(self) -> list[LenientConsentBudget]:
        out: list[LenientConsentBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_consent_budget_store() -> LenientConsentBudgetStore:
    return MemoryLenientConsentBudgetStore(items={}, order=[])


@dataclass
class CachedLenientConsentBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientConsentBudgetStore
    entries: dict[str, LenientConsentBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientConsentBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientConsentBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientConsentBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientConsentBudget]:
        return self.inner.list()


def new_cached_lenient_consent_budget_store(
    inner: MemoryLenientConsentBudgetStore,
    ttl: int,
    clock: Clock,
) -> LenientConsentBudgetStore:
    return CachedLenientConsentBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientConsentBudgetQuery:
    """Selects lenient consent budgets. Empty fields match all."""

    segment: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientConsentBudget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientConsentBudget]) -> list[LenientConsentBudget]:
        matched: list[LenientConsentBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_consent_budgets(
    store: LenientConsentBudgetStore,
    query: LenientConsentBudgetQuery,
) -> list[LenientConsentBudget]:
    return query.apply(store.list())


class LenientConsentBudgetFactor(Protocol):
    """One step of the lenient consent budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientConsentBudget, value: float) -> float: ...


@dataclass
class MinimumLenientConsentBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientConsentBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientConsentBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientConsentBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLenientConsentBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientConsentBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentLenientConsentBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: LenientConsentBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientConsentBudgetEngine:
    """Runs the lenient consent budget steps in order and keeps a trace of each."""

    steps: list[LenientConsentBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientConsentBudget) -> float:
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

    def evaluate_all(self, items: list[LenientConsentBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_consent_budget_engine() -> LenientConsentBudgetEngine:
    return LenientConsentBudgetEngine(
        steps=[MinimumLenientConsentBudgetAdjuster(minimum=12.4), CapLenientConsentBudgetAdjuster(cap=29697.0), RoundingLenientConsentBudgetAdjuster(step=0.1), SegmentLenientConsentBudgetAdjuster(factors={"retail": 0.89, "central": 1.2, "west": 1.07})],
        trace=[],
        floor=3.6,
        ceiling=50986.1,
    )


@dataclass
class LenientConsentBudgetReport:
    """Totals of lenient consent budgets by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_lenient_consent_budget_report(
    title: str,
    items: list[LenientConsentBudget],
    clock: Clock,
) -> LenientConsentBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientConsentBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientConsentBudgetService:
    """Moves lenient consent budgets through their life cycle and keeps a journal of what it did."""

    store: LenientConsentBudgetStore
    validator: LenientConsentBudgetValidator
    clock: Clock
    journal: list[str]
    engine: LenientConsentBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient consent budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientConsentBudgetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient consent budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientConsentBudgetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient consent budget {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_lenient_consent_budget_service(
    store: LenientConsentBudgetStore,
    clock: Clock,
) -> LenientConsentBudgetService:
    return LenientConsentBudgetService(
        store=store,
        validator=default_lenient_consent_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_consent_budget_engine(),
    )


def merge_lenient_consent_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_consent_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def lenient_consent_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def lenient_consent_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21907.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21907.0:
            break
        spent += amount
        accepted += 1
    return accepted
