"""Fallback evaluation ledgers: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackEvaluationLedgerStatus(StrEnum):
    """Where a fallback evaluation ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackEvaluationLedger:
    """A fallback evaluation ledger as the evaluation team keeps it."""

    code: str
    title: str
    reviewer: str
    score: float
    limit: int
    summary: str
    ratio: float
    status: FallbackEvaluationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackEvaluationLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackEvaluationLedgerStatus) -> bool:
        match self.status:
            case FallbackEvaluationLedgerStatus.PROPOSED:
                return next_ == FallbackEvaluationLedgerStatus.APPROVED or next_ == FallbackEvaluationLedgerStatus.REJECTED
            case FallbackEvaluationLedgerStatus.APPROVED:
                return next_ == FallbackEvaluationLedgerStatus.REJECTED or next_ == FallbackEvaluationLedgerStatus.WITHDRAWN
            case FallbackEvaluationLedgerStatus.REJECTED:
                return next_ == FallbackEvaluationLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackEvaluationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback evaluation ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(self.score * self.ratio, 2)

    def copy(self) -> FallbackEvaluationLedger:
        return FallbackEvaluationLedger(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            score=self.score,
            limit=self.limit,
            summary=self.summary,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_evaluation_ledger(code: str, title: str) -> FallbackEvaluationLedger:
    """Starts a fallback evaluation ledger in status proposed."""
    return FallbackEvaluationLedger(
        code=code,
        title=title,
        reviewer="",
        score=0.0,
        limit=0,
        summary="",
        ratio=0.0,
        status=FallbackEvaluationLedgerStatus.PROPOSED,
    )


class FallbackEvaluationLedgerRule(Protocol):
    """A rule a fallback evaluation ledger must pass. Check returns its problems, or none."""

    def check(self, item: FallbackEvaluationLedger) -> list[str]: ...


@dataclass
class FallbackEvaluationLedgerTitleLengthRule:
    max_length: int

    def check(self, item: FallbackEvaluationLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackEvaluationLedgerRequiredTitleRule:
    message: str

    def check(self, item: FallbackEvaluationLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackEvaluationLedgerSummaryLengthRule:
    max_length: int

    def check(self, item: FallbackEvaluationLedger) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackEvaluationLedgerValidator:
    """Runs every rule of a fallback evaluation ledger."""

    rules: list[FallbackEvaluationLedgerRule]

    def validate(self, item: FallbackEvaluationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackEvaluationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackEvaluationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_evaluation_ledger_validator() -> FallbackEvaluationLedgerValidator:
    return FallbackEvaluationLedgerValidator(
        rules=[FallbackEvaluationLedgerTitleLengthRule(max_length=32), FallbackEvaluationLedgerRequiredTitleRule(message="fallback evaluation ledger needs an entry"), FallbackEvaluationLedgerSummaryLengthRule(max_length=80)],
    )


class FallbackEvaluationLedgerStore(Protocol):
    """Keeps fallback evaluation ledgers by code."""

    def find(self, code: str) -> FallbackEvaluationLedger | None: ...

    def save(self, item: FallbackEvaluationLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackEvaluationLedger]: ...


@dataclass
class MemoryFallbackEvaluationLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackEvaluationLedger]
    order: list[str]

    def find(self, code: str) -> FallbackEvaluationLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackEvaluationLedger) -> None:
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

    def list(self) -> list[FallbackEvaluationLedger]:
        out: list[FallbackEvaluationLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_evaluation_ledger_store() -> FallbackEvaluationLedgerStore:
    return MemoryFallbackEvaluationLedgerStore(items={}, order=[])


@dataclass
class CachedFallbackEvaluationLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackEvaluationLedgerStore
    entries: dict[str, FallbackEvaluationLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackEvaluationLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackEvaluationLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackEvaluationLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackEvaluationLedger]:
        return self.inner.list()


def new_cached_fallback_evaluation_ledger_store(
    inner: MemoryFallbackEvaluationLedgerStore,
    ttl: int,
    clock: Clock,
) -> FallbackEvaluationLedgerStore:
    return CachedFallbackEvaluationLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackEvaluationLedgerQuery:
    """Selects fallback evaluation ledgers. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackEvaluationLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackEvaluationLedger]) -> list[FallbackEvaluationLedger]:
        matched: list[FallbackEvaluationLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_evaluation_ledgers(
    store: FallbackEvaluationLedgerStore,
    query: FallbackEvaluationLedgerQuery,
) -> list[FallbackEvaluationLedger]:
    return query.apply(store.list())


class FallbackEvaluationLedgerAdjuster(Protocol):
    """One step of the fallback evaluation ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackEvaluationLedger, value: float) -> float: ...


@dataclass
class CapFallbackEvaluationLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackEvaluationLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackEvaluationLedgerLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: FallbackEvaluationLedger, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class PercentFallbackEvaluationLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackEvaluationLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackEvaluationLedgerEngine:
    """Runs the fallback evaluation ledger steps in order and keeps a trace of each."""

    steps: list[FallbackEvaluationLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackEvaluationLedger) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackEvaluationLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_evaluation_ledger_engine() -> FallbackEvaluationLedgerEngine:
    return FallbackEvaluationLedgerEngine(
        steps=[CapFallbackEvaluationLedgerAdjuster(cap=39754.0), FallbackEvaluationLedgerLimitOffsetAdjuster(weight=0.99), PercentFallbackEvaluationLedgerAdjuster(percent=12.4)],
        trace=[],
        floor=3.7,
        ceiling=24453.0,
    )


@dataclass
class FallbackEvaluationLedgerView:
    """How screens and exports show a fallback evaluation ledger."""

    code: str
    title: str
    reviewer_text: str
    score: str
    limit: str
    summary: str
    ratio: str
    status_label: str


def to_fallback_evaluation_ledger_view(item: FallbackEvaluationLedger) -> FallbackEvaluationLedgerView:
    return FallbackEvaluationLedgerView(
        code=item.code,
        title=item.title,
        reviewer_text=item.reviewer,
        score=format(item.score, ".2f"),
        limit=str(item.limit),
        summary=item.summary,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_evaluation_ledger_views(
    items: list[FallbackEvaluationLedger],
) -> list[FallbackEvaluationLedgerView]:
    views: list[FallbackEvaluationLedgerView] = []
    for item in items:
        views.append(to_fallback_evaluation_ledger_view(item))
    return views


def sum_fallback_evaluation_ledger_view(view: FallbackEvaluationLedgerView) -> float:
    parsed_score = float(view.score)
    parsed_limit = int(view.limit)
    parsed_ratio = float(view.ratio)
    return parsed_score + float(parsed_limit) + parsed_ratio


@dataclass
class FallbackEvaluationLedgerReport:
    """Totals of fallback evaluation ledgers by title."""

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


def build_fallback_evaluation_ledger_report(
    title: str,
    items: list[FallbackEvaluationLedger],
    clock: Clock,
) -> FallbackEvaluationLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackEvaluationLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackEvaluationLedgerService:
    """Moves fallback evaluation ledgers through their life cycle and keeps a journal of what it did."""

    store: FallbackEvaluationLedgerStore
    validator: FallbackEvaluationLedgerValidator
    clock: Clock
    journal: list[str]
    engine: FallbackEvaluationLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackEvaluationLedgerStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackEvaluationLedgerStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation ledger {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_fallback_evaluation_ledger_service(
    store: FallbackEvaluationLedgerStore,
    clock: Clock,
) -> FallbackEvaluationLedgerService:
    return FallbackEvaluationLedgerService(
        store=store,
        validator=default_fallback_evaluation_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_evaluation_ledger_engine(),
    )


def merge_fallback_evaluation_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_evaluation_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
