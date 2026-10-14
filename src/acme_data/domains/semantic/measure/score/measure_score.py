"""Measure scores: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MeasureScoreStatus(StrEnum):
    """Where a measure score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MeasureScore:
    """A measure score as the measure team keeps it."""

    code: str
    label: str
    feature_name: str
    grace_days: int
    title: str
    status: MeasureScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MeasureScoreStatus) -> bool:
        match self.status:
            case MeasureScoreStatus.IDLE:
                return next_ == MeasureScoreStatus.READY or next_ == MeasureScoreStatus.DRAINING
            case MeasureScoreStatus.WARMING:
                return next_ == MeasureScoreStatus.STOPPED
            case MeasureScoreStatus.READY:
                match next_:
                    case MeasureScoreStatus.DRAINING | MeasureScoreStatus.STOPPED:
                        return True
                return False
            case MeasureScoreStatus.DRAINING:
                match next_:
                    case MeasureScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> MeasureScore:
        return MeasureScore(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            grace_days=self.grace_days,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_measure_score(code: str, label: str) -> MeasureScore:
    """Starts a measure score in status idle."""
    return MeasureScore(
        code=code,
        label=label,
        feature_name="",
        grace_days=0,
        title="",
        status=MeasureScoreStatus.IDLE,
    )


class MeasureScoreRule(Protocol):
    """A rule a measure score must pass. Check returns its problems, or none."""

    def check(self, item: MeasureScore) -> list[str]: ...


@dataclass
class MeasureScoreRequiredFeatureNameRule:
    message: str

    def check(self, item: MeasureScore) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureScoreLabelLengthRule:
    max_length: int

    def check(self, item: MeasureScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureScoreCodePrefixRule:
    prefix: str

    def check(self, item: MeasureScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureScoreRequiredLabelRule:
    message: str

    def check(self, item: MeasureScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureScoreRequiredTitleRule:
    message: str

    def check(self, item: MeasureScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureScoreValidator:
    """Runs every rule of a measure score."""

    rules: list[MeasureScoreRule]

    def validate(self, item: MeasureScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_score_validator() -> MeasureScoreValidator:
    return MeasureScoreValidator(
        rules=[MeasureScoreRequiredFeatureNameRule(message="measure score needs a value"), MeasureScoreLabelLengthRule(max_length=1000), MeasureScoreCodePrefixRule(prefix="Q"), MeasureScoreRequiredLabelRule(message="measure score needs an entry"), MeasureScoreRequiredTitleRule(message="measure score needs this field")],
    )


class MeasureScoreStore(Protocol):
    """Keeps measure scores by code."""

    def find(self, code: str) -> MeasureScore | None: ...

    def save(self, item: MeasureScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureScore]: ...


@dataclass
class MemoryMeasureScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureScore]
    order: list[str]

    def find(self, code: str) -> MeasureScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureScore) -> None:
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

    def list(self) -> list[MeasureScore]:
        out: list[MeasureScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_score_store() -> MeasureScoreStore:
    return MemoryMeasureScoreStore(items={}, order=[])


@dataclass
class CachedMeasureScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureScoreStore
    entries: dict[str, MeasureScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureScore]:
        return self.inner.list()


def new_cached_measure_score_store(inner: MemoryMeasureScoreStore, ttl: int, clock: Clock) -> MeasureScoreStore:
    return CachedMeasureScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureScoreQuery:
    """Selects measure scores. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureScore]) -> list[MeasureScore]:
        matched: list[MeasureScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_scores(store: MeasureScoreStore, query: MeasureScoreQuery) -> list[MeasureScore]:
    return query.apply(store.list())


class MeasureScoreAdjuster(Protocol):
    """One step of the measure score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureScore, value: float) -> float: ...


@dataclass
class CapMeasureScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelMeasureScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: MeasureScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MeasureScoreGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: MeasureScore, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class PercentMeasureScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MeasureScoreEngine:
    """Runs the measure score steps in order and keeps a trace of each."""

    steps: list[MeasureScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MeasureScore) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_measure_score_engine() -> MeasureScoreEngine:
    return MeasureScoreEngine(
        steps=[CapMeasureScoreAdjuster(cap=17029.0), LabelMeasureScoreAdjuster(factors={"central": 1.09}), MeasureScoreGraceDaysOffsetAdjuster(weight=1.68), PercentMeasureScoreAdjuster(percent=-3.9)],
        trace=[],
        floor=1.3,
        ceiling=23482.9,
    )


@dataclass
class MeasureScoreView:
    """How screens and exports show a measure score."""

    code_text: str
    label_text: str
    feature_name: str
    grace_days_text: str
    title: str
    status_label: str


def to_measure_score_view(item: MeasureScore) -> MeasureScoreView:
    return MeasureScoreView(
        code_text=item.code,
        label_text=item.label,
        feature_name=truncate(item.feature_name, 64),
        grace_days_text=str(item.grace_days),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_measure_score_views(items: list[MeasureScore]) -> list[MeasureScoreView]:
    views: list[MeasureScoreView] = []
    for item in items:
        views.append(to_measure_score_view(item))
    return views


def sum_measure_score_view(view: MeasureScoreView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_grace_days)


@dataclass
class MeasureScoreReport:
    """Totals of measure scores by label."""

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


def build_measure_score_report(title: str, items: list[MeasureScore], clock: Clock) -> MeasureScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return MeasureScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MeasureScoreManager:
    """Moves measure scores through their life cycle and keeps a journal of what it did."""

    store: MeasureScoreStore
    validator: MeasureScoreValidator
    clock: Clock
    journal: list[str]
    engine: MeasureScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure score {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureScoreStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureScoreStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure score {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_measure_score_manager(store: MeasureScoreStore, clock: Clock) -> MeasureScoreManager:
    return MeasureScoreManager(
        store=store,
        validator=default_measure_score_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_score_engine(),
    )


def classify_measure_score(score: float) -> str:
    """Names the band a measure score score falls in."""
    if score < 14.2:
        return "high"
    if score < 68.1:
        return "low"
    if score < 96.7:
        return "medium"
    return "ok"


def measure_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70417.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70417.0:
            break
        spent += amount
        accepted += 1
    return accepted


def measure_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
