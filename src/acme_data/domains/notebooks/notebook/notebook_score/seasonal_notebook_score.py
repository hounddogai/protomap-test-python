"""Seasonal notebook scores: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalNotebookScoreStatus(StrEnum):
    """Where a seasonal notebook score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalNotebookScore:
    """One seasonal notebook score, with what the planners need to act on it."""

    code: str
    title: str
    priority: int
    category: str
    updated_at: int
    ends_at: int
    currency: str
    version: int
    status: SeasonalNotebookScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalNotebookScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalNotebookScoreStatus) -> bool:
        match self.status:
            case SeasonalNotebookScoreStatus.DRAFT:
                match next_:
                    case SeasonalNotebookScoreStatus.PENDING | SeasonalNotebookScoreStatus.SUSPENDED:
                        return True
                return False
            case SeasonalNotebookScoreStatus.PENDING:
                match next_:
                    case SeasonalNotebookScoreStatus.ACTIVE | SeasonalNotebookScoreStatus.SUSPENDED:
                        return True
                return False
            case SeasonalNotebookScoreStatus.ACTIVE:
                return next_ == SeasonalNotebookScoreStatus.SUSPENDED or next_ == SeasonalNotebookScoreStatus.CLOSED
            case SeasonalNotebookScoreStatus.SUSPENDED:
                return next_ == SeasonalNotebookScoreStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalNotebookScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal notebook score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'seasonal notebook score'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.priority) + float(self.version), 2)

    def copy(self) -> SeasonalNotebookScore:
        return SeasonalNotebookScore(
            code=self.code,
            title=self.title,
            priority=self.priority,
            category=self.category,
            updated_at=self.updated_at,
            ends_at=self.ends_at,
            currency=self.currency,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_notebook_score(code: str, title: str) -> SeasonalNotebookScore:
    """Starts a seasonal notebook score in status draft."""
    return SeasonalNotebookScore(
        code=code,
        title=title,
        priority=0,
        category="",
        updated_at=0,
        ends_at=0,
        currency="",
        version=0,
        status=SeasonalNotebookScoreStatus.DRAFT,
    )


class SeasonalNotebookScoreRule(Protocol):
    """A rule a seasonal notebook score must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalNotebookScore) -> list[str]: ...


@dataclass
class SeasonalNotebookScoreCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalNotebookScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalNotebookScoreVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalNotebookScore) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class SeasonalNotebookScoreAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: SeasonalNotebookScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is unknown"]
        return []


@dataclass
class SeasonalNotebookScoreValidator:
    """Runs every rule of a seasonal notebook score."""

    rules: list[SeasonalNotebookScoreRule]

    def validate(self, item: SeasonalNotebookScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalNotebookScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalNotebookScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_notebook_score_validator() -> SeasonalNotebookScoreValidator:
    return SeasonalNotebookScoreValidator(
        rules=[SeasonalNotebookScoreCodeLengthRule(max_length=1000), SeasonalNotebookScoreVersionRangeRule(min=80, max=1000), SeasonalNotebookScoreAllowedCurrencyRule(allowed=[])],
    )


class SeasonalNotebookScoreStore(Protocol):
    """Keeps seasonal notebook scores by code."""

    def find(self, code: str) -> SeasonalNotebookScore | None: ...

    def save(self, item: SeasonalNotebookScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalNotebookScore]: ...


@dataclass
class MemorySeasonalNotebookScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalNotebookScore]
    order: list[str]

    def find(self, code: str) -> SeasonalNotebookScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalNotebookScore) -> None:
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

    def list(self) -> list[SeasonalNotebookScore]:
        out: list[SeasonalNotebookScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_notebook_score_store() -> SeasonalNotebookScoreStore:
    return MemorySeasonalNotebookScoreStore(items={}, order=[])


@dataclass
class CachedSeasonalNotebookScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalNotebookScoreStore
    entries: dict[str, SeasonalNotebookScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalNotebookScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalNotebookScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalNotebookScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalNotebookScore]:
        return self.inner.list()


def new_cached_seasonal_notebook_score_store(
    inner: MemorySeasonalNotebookScoreStore,
    ttl: int,
    clock: Clock,
) -> SeasonalNotebookScoreStore:
    return CachedSeasonalNotebookScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalNotebookScoreQuery:
    """Selects seasonal notebook scores. Empty fields match all."""

    category: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalNotebookScore) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalNotebookScore]) -> list[SeasonalNotebookScore]:
        matched: list[SeasonalNotebookScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_notebook_scores(
    store: SeasonalNotebookScoreStore,
    query: SeasonalNotebookScoreQuery,
) -> list[SeasonalNotebookScore]:
    return query.apply(store.list())


class SeasonalNotebookScoreStep(Protocol):
    """One step of the seasonal notebook score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalNotebookScore, value: float) -> float: ...


@dataclass
class SeasonalNotebookScorePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: SeasonalNotebookScore, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class FlaggedSeasonalNotebookScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalNotebookScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalNotebookScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalNotebookScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategorySeasonalNotebookScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: SeasonalNotebookScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalNotebookScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalNotebookScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalNotebookScoreEngine:
    """Runs the seasonal notebook score steps in order and keeps a trace of each."""

    steps: list[SeasonalNotebookScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalNotebookScore) -> float:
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

    def evaluate_all(self, items: list[SeasonalNotebookScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_notebook_score_engine(flags: Registry) -> SeasonalNotebookScoreEngine:
    return SeasonalNotebookScoreEngine(
        steps=[SeasonalNotebookScorePriorityOffsetAdjuster(weight=1.95), FlaggedSeasonalNotebookScoreAdjuster(flags=flags, flag="seasonal-notebook-score-scheduled", percent=7.7), TieredSeasonalNotebookScoreAdjuster(bounds=[651.0, 5041.0, 5397.0, 5555.0], rates=[1.18, 0.9, 1.17, 0.94]), CategorySeasonalNotebookScoreAdjuster(factors={"west": 0.85, "central": 1.06, "online": 1.23}), MinimumSeasonalNotebookScoreAdjuster(minimum=42.9)],
        trace=[],
        floor=4.4,
        ceiling=31330.7,
    )


@dataclass
class SeasonalNotebookScoreReport:
    """Totals of seasonal notebook scores by category."""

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


def build_seasonal_notebook_score_report(
    title: str,
    items: list[SeasonalNotebookScore],
    clock: Clock,
) -> SeasonalNotebookScoreReport:
    groups: dict[str, list[SeasonalNotebookScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalNotebookScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return SeasonalNotebookScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalNotebookScoreWorkflow:
    """Moves seasonal notebook scores through their life cycle and keeps a journal of what it did."""

    store: SeasonalNotebookScoreStore
    validator: SeasonalNotebookScoreValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalNotebookScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal notebook score {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalNotebookScoreStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal notebook score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalNotebookScoreStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal notebook score {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_notebook_score_workflow(
    store: SeasonalNotebookScoreStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalNotebookScoreWorkflow:
    return SeasonalNotebookScoreWorkflow(
        store=store,
        validator=default_seasonal_notebook_score_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_notebook_score_engine(flags),
    )


def normalize_seasonal_notebook_score_code(code: str) -> str:
    """Puts a seasonal notebook score code in its canonical SNS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SNS-"):
        return clean
    return f"SNS-{clean.replace(' ', '-')}"


def seasonal_notebook_score_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def seasonal_notebook_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_seasonal_notebook_score(score: float) -> str:
    """Names the band a seasonal notebook score score falls in."""
    if score < 46.9:
        return "minimal"
    if score < 95.6:
        return "watch"
    return "ok"
