"""Fallback check run scores: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackCheckRunScoreStatus(StrEnum):
    """Where a fallback check run score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackCheckRunScore:
    """A fallback check run score. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    label: str
    category: str
    status: FallbackCheckRunScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCheckRunScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackCheckRunScoreStatus) -> bool:
        match self.status:
            case FallbackCheckRunScoreStatus.IDLE:
                return next_ == FallbackCheckRunScoreStatus.WARMING or next_ == FallbackCheckRunScoreStatus.READY
            case FallbackCheckRunScoreStatus.WARMING:
                match next_:
                    case FallbackCheckRunScoreStatus.READY:
                        return True
                return False
            case FallbackCheckRunScoreStatus.READY:
                return next_ == FallbackCheckRunScoreStatus.STOPPED
            case FallbackCheckRunScoreStatus.DRAINING:
                return next_ == FallbackCheckRunScoreStatus.STOPPED
        return False

    def move_to(self, next_: FallbackCheckRunScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback check run score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> FallbackCheckRunScore:
        return FallbackCheckRunScore(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            label=self.label,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_check_run_score(code: str, title: str) -> FallbackCheckRunScore:
    """Starts a fallback check run score in status idle."""
    return FallbackCheckRunScore(
        code=code,
        title=title,
        ends_at=0,
        label="",
        category="",
        status=FallbackCheckRunScoreStatus.IDLE,
    )


class FallbackCheckRunScoreRule(Protocol):
    """A rule a fallback check run score must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCheckRunScore) -> list[str]: ...


@dataclass
class FallbackCheckRunScoreRequiredTitleRule:
    message: str

    def check(self, item: FallbackCheckRunScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCheckRunScoreCodeLengthRule:
    max_length: int

    def check(self, item: FallbackCheckRunScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCheckRunScoreCodePrefixRule:
    prefix: str

    def check(self, item: FallbackCheckRunScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackCheckRunScoreLabelLengthRule:
    max_length: int

    def check(self, item: FallbackCheckRunScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCheckRunScoreValidator:
    """Runs every rule of a fallback check run score."""

    rules: list[FallbackCheckRunScoreRule]

    def validate(self, item: FallbackCheckRunScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackCheckRunScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCheckRunScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_check_run_score_validator() -> FallbackCheckRunScoreValidator:
    return FallbackCheckRunScoreValidator(
        rules=[FallbackCheckRunScoreRequiredTitleRule(message="fallback check run score needs an entry"), FallbackCheckRunScoreCodeLengthRule(max_length=32), FallbackCheckRunScoreCodePrefixRule(prefix="OPS"), FallbackCheckRunScoreLabelLengthRule(max_length=255)],
    )


class FallbackCheckRunScoreStore(Protocol):
    """Keeps fallback check run scores by code."""

    def find(self, code: str) -> FallbackCheckRunScore | None: ...

    def save(self, item: FallbackCheckRunScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCheckRunScore]: ...


@dataclass
class MemoryFallbackCheckRunScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCheckRunScore]
    order: list[str]

    def find(self, code: str) -> FallbackCheckRunScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCheckRunScore) -> None:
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

    def list(self) -> list[FallbackCheckRunScore]:
        out: list[FallbackCheckRunScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_check_run_score_store() -> FallbackCheckRunScoreStore:
    return MemoryFallbackCheckRunScoreStore(items={}, order=[])


@dataclass
class CachedFallbackCheckRunScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCheckRunScoreStore
    entries: dict[str, FallbackCheckRunScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCheckRunScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCheckRunScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCheckRunScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCheckRunScore]:
        return self.inner.list()


def new_cached_fallback_check_run_score_store(
    inner: MemoryFallbackCheckRunScoreStore,
    ttl: int,
    clock: Clock,
) -> FallbackCheckRunScoreStore:
    return CachedFallbackCheckRunScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCheckRunScoreQuery:
    """Selects fallback check run scores. Empty fields match all."""

    category: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCheckRunScore) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCheckRunScore]) -> list[FallbackCheckRunScore]:
        matched: list[FallbackCheckRunScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_check_run_scores(
    store: FallbackCheckRunScoreStore,
    query: FallbackCheckRunScoreQuery,
) -> list[FallbackCheckRunScore]:
    return query.apply(store.list())


class FallbackCheckRunScoreStep(Protocol):
    """One step of the fallback check run score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackCheckRunScore, value: float) -> float: ...


@dataclass
class FlaggedFallbackCheckRunScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackCheckRunScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackCheckRunScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackCheckRunScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredFallbackCheckRunScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackCheckRunScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentFallbackCheckRunScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackCheckRunScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackCheckRunScoreEngine:
    """Runs the fallback check run score steps in order and keeps a trace of each."""

    steps: list[FallbackCheckRunScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackCheckRunScore) -> float:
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

    def evaluate_all(self, items: list[FallbackCheckRunScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_check_run_score_engine(flags: Registry) -> FallbackCheckRunScoreEngine:
    return FallbackCheckRunScoreEngine(
        steps=[FlaggedFallbackCheckRunScoreAdjuster(flags=flags, flag="fallback-check-run-score-fallback", percent=-4.2), CapFallbackCheckRunScoreAdjuster(cap=5040.0), TieredFallbackCheckRunScoreAdjuster(bounds=[1485.0, 2568.0, 7691.0, 9540.0], rates=[1.05, 0.99, 0.86, 0.88]), PercentFallbackCheckRunScoreAdjuster(percent=-22.3)],
        trace=[],
        floor=2.5,
        ceiling=11492.0,
    )


@dataclass
class FallbackCheckRunScoreReport:
    """Totals of fallback check run scores by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_fallback_check_run_score_report(
    title: str,
    items: list[FallbackCheckRunScore],
    clock: Clock,
) -> FallbackCheckRunScoreReport:
    groups: dict[str, list[FallbackCheckRunScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackCheckRunScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return FallbackCheckRunScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_check_run_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_fallback_check_run_score_code(code: str) -> str:
    """Puts a fallback check run score code in its canonical FCRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCRS-"):
        return clean
    return f"FCRS-{clean.replace(' ', '-')}"


def fallback_check_run_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14943.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14943.0:
            break
        spent += amount
        accepted += 1
    return accepted
