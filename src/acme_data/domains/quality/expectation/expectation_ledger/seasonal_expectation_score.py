"""Seasonal expectation scores: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalExpectationScoreStatus(StrEnum):
    """Where a seasonal expectation score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalExpectationScore:
    """A seasonal expectation score. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    active: bool
    notes: str
    updated_at: int
    status: SeasonalExpectationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExpectationScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExpectationScoreStatus) -> bool:
        match self.status:
            case SeasonalExpectationScoreStatus.REQUESTED:
                match next_:
                    case SeasonalExpectationScoreStatus.REVOKED | SeasonalExpectationScoreStatus.EXPIRED:
                        return True
                return False
            case SeasonalExpectationScoreStatus.GRANTED:
                return next_ == SeasonalExpectationScoreStatus.EXPIRED
            case SeasonalExpectationScoreStatus.REVOKED:
                match next_:
                    case SeasonalExpectationScoreStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExpectationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal expectation score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'seasonal expectation score'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.updated_at) + float(self.freshness_hours), 2)

    def copy(self) -> SeasonalExpectationScore:
        return SeasonalExpectationScore(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            active=self.active,
            notes=self.notes,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_expectation_score(code: str, label: str) -> SeasonalExpectationScore:
    """Starts a seasonal expectation score in status requested."""
    return SeasonalExpectationScore(
        code=code,
        label=label,
        freshness_hours=0,
        active=False,
        notes="",
        updated_at=0,
        status=SeasonalExpectationScoreStatus.REQUESTED,
    )


class SeasonalExpectationScoreRule(Protocol):
    """A rule a seasonal expectation score must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExpectationScore) -> list[str]: ...


@dataclass
class SeasonalExpectationScoreRequiredNotesRule:
    message: str

    def check(self, item: SeasonalExpectationScore) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExpectationScoreFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExpectationScore) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExpectationScoreCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalExpectationScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExpectationScoreLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalExpectationScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExpectationScoreValidator:
    """Runs every rule of a seasonal expectation score."""

    rules: list[SeasonalExpectationScoreRule]

    def validate(self, item: SeasonalExpectationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExpectationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExpectationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_expectation_score_validator() -> SeasonalExpectationScoreValidator:
    return SeasonalExpectationScoreValidator(
        rules=[SeasonalExpectationScoreRequiredNotesRule(message="seasonal expectation score needs this field"), SeasonalExpectationScoreFreshnessHoursRangeRule(min=64, max=80), SeasonalExpectationScoreCodeLengthRule(max_length=120), SeasonalExpectationScoreLabelLengthRule(max_length=255)],
    )


class SeasonalExpectationScoreStore(Protocol):
    """Keeps seasonal expectation scores by code."""

    def find(self, code: str) -> SeasonalExpectationScore | None: ...

    def save(self, item: SeasonalExpectationScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExpectationScore]: ...


@dataclass
class MemorySeasonalExpectationScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExpectationScore]
    order: list[str]

    def find(self, code: str) -> SeasonalExpectationScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExpectationScore) -> None:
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

    def list(self) -> list[SeasonalExpectationScore]:
        out: list[SeasonalExpectationScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_expectation_score_store() -> SeasonalExpectationScoreStore:
    return MemorySeasonalExpectationScoreStore(items={}, order=[])


@dataclass
class CachedSeasonalExpectationScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExpectationScoreStore
    entries: dict[str, SeasonalExpectationScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExpectationScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExpectationScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExpectationScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExpectationScore]:
        return self.inner.list()


def new_cached_seasonal_expectation_score_store(
    inner: MemorySeasonalExpectationScoreStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExpectationScoreStore:
    return CachedSeasonalExpectationScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExpectationScoreQuery:
    """Selects seasonal expectation scores. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExpectationScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExpectationScore]) -> list[SeasonalExpectationScore]:
        matched: list[SeasonalExpectationScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_expectation_scores(
    store: SeasonalExpectationScoreStore,
    query: SeasonalExpectationScoreQuery,
) -> list[SeasonalExpectationScore]:
    return query.apply(store.list())


class SeasonalExpectationScoreAdjuster(Protocol):
    """One step of the seasonal expectation score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExpectationScore, value: float) -> float: ...


@dataclass
class CapSeasonalExpectationScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExpectationScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalExpectationScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExpectationScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalExpectationScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExpectationScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSeasonalExpectationScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExpectationScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExpectationScoreEngine:
    """Runs the seasonal expectation score steps in order and keeps a trace of each."""

    steps: list[SeasonalExpectationScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalExpectationScore) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalExpectationScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_expectation_score_engine(flags: Registry) -> SeasonalExpectationScoreEngine:
    return SeasonalExpectationScoreEngine(
        steps=[CapSeasonalExpectationScoreAdjuster(cap=21766.0), FlaggedSeasonalExpectationScoreAdjuster(flags=flags, flag="seasonal-expectation-score-global", percent=6.9), TieredSeasonalExpectationScoreAdjuster(bounds=[4353.0, 4699.0], rates=[1.11, 0.88]), PercentSeasonalExpectationScoreAdjuster(percent=9.6)],
        trace=[],
        floor=2.3,
        ceiling=65669.9,
    )


@dataclass
class SeasonalExpectationScoreView:
    """How screens and exports show a seasonal expectation score."""

    code: str
    label: str
    freshness_hours: str
    active: str
    notes: str
    updated_at_text: str
    status_label: str


def to_seasonal_expectation_score_view(item: SeasonalExpectationScore) -> SeasonalExpectationScoreView:
    return SeasonalExpectationScoreView(
        code=item.code,
        label=item.label,
        freshness_hours=str(item.freshness_hours),
        active=f"{item.active}",
        notes=item.notes,
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_expectation_score_views(
    items: list[SeasonalExpectationScore],
) -> list[SeasonalExpectationScoreView]:
    views: list[SeasonalExpectationScoreView] = []
    for item in items:
        views.append(to_seasonal_expectation_score_view(item))
    return views


def sum_seasonal_expectation_score_view(view: SeasonalExpectationScoreView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_freshness_hours) + float(parsed_updated_at)


@dataclass
class SeasonalExpectationScoreReport:
    """Totals of seasonal expectation scores by label."""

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


def build_seasonal_expectation_score_report(
    title: str,
    items: list[SeasonalExpectationScore],
    clock: Clock,
) -> SeasonalExpectationScoreReport:
    groups: dict[str, list[SeasonalExpectationScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalExpectationScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return SeasonalExpectationScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalExpectationScoreWorkflow:
    """Moves seasonal expectation scores through their life cycle and keeps a journal of what it did."""

    store: SeasonalExpectationScoreStore
    validator: SeasonalExpectationScoreValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExpectationScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal expectation score {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExpectationScoreStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal expectation score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExpectationScoreStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal expectation score {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_seasonal_expectation_score_workflow(
    store: SeasonalExpectationScoreStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalExpectationScoreWorkflow:
    return SeasonalExpectationScoreWorkflow(
        store=store,
        validator=default_seasonal_expectation_score_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_expectation_score_engine(flags),
    )


def seasonal_expectation_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def seasonal_expectation_score_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
