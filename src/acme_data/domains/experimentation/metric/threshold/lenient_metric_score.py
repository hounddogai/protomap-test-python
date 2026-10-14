"""Lenient metric scores: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.fallback_experiment_entry.pending_experiment_entry import (
    PendingExperimentEntry,
)
from acme_data.domains.experimentation.experiment.fallback_experiment_entry.tiered_experiment_threshold import (
    tiered_experiment_threshold_weight,
)
from acme_data.domains.experimentation.variant.group.weighted_variant_snapshot import (
    WeightedVariantSnapshot,
    weighted_variant_snapshot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientMetricScoreStatus(StrEnum):
    """Where a lenient metric score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientMetricScore:
    """The record of a lenient metric score and its current status."""

    code: str
    label: str
    category: str
    grace_days: int
    retries: int
    notes: str
    locale: str
    amount: float
    status: LenientMetricScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMetricScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientMetricScoreStatus) -> bool:
        match self.status:
            case LenientMetricScoreStatus.IDLE:
                return next_ == LenientMetricScoreStatus.WARMING or next_ == LenientMetricScoreStatus.STOPPED
            case LenientMetricScoreStatus.WARMING:
                match next_:
                    case LenientMetricScoreStatus.READY | LenientMetricScoreStatus.DRAINING:
                        return True
                return False
            case LenientMetricScoreStatus.READY:
                return next_ == LenientMetricScoreStatus.DRAINING or next_ == LenientMetricScoreStatus.STOPPED
            case LenientMetricScoreStatus.DRAINING:
                match next_:
                    case LenientMetricScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMetricScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient metric score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient metric score'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.grace_days) - float(self.retries), 2)

    def copy(self) -> LenientMetricScore:
        return LenientMetricScore(
            code=self.code,
            label=self.label,
            category=self.category,
            grace_days=self.grace_days,
            retries=self.retries,
            notes=self.notes,
            locale=self.locale,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_metric_score(code: str, label: str) -> LenientMetricScore:
    """Starts a lenient metric score in status idle."""
    return LenientMetricScore(
        code=code,
        label=label,
        category="",
        grace_days=0,
        retries=0,
        notes="",
        locale="",
        amount=0.0,
        status=LenientMetricScoreStatus.IDLE,
    )


class LenientMetricScoreRule(Protocol):
    """A rule a lenient metric score must pass. Check returns its problems, or none."""

    def check(self, item: LenientMetricScore) -> list[str]: ...


@dataclass
class LenientMetricScoreAmountRangeRule:
    min: float
    max: float

    def check(self, item: LenientMetricScore) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class LenientMetricScoreCodeLengthRule:
    max_length: int

    def check(self, item: LenientMetricScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMetricScoreRequiredLabelRule:
    message: str

    def check(self, item: LenientMetricScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMetricScoreValidator:
    """Runs every rule of a lenient metric score."""

    rules: list[LenientMetricScoreRule]

    def validate(self, item: LenientMetricScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientMetricScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMetricScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_metric_score_validator() -> LenientMetricScoreValidator:
    return LenientMetricScoreValidator(
        rules=[LenientMetricScoreAmountRangeRule(min=8.3, max=2908.9), LenientMetricScoreCodeLengthRule(max_length=3600), LenientMetricScoreRequiredLabelRule(message="lenient metric score needs this field")],
    )


class LenientMetricScoreStore(Protocol):
    """Keeps lenient metric scores by code."""

    def find(self, code: str) -> LenientMetricScore | None: ...

    def save(self, item: LenientMetricScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMetricScore]: ...


@dataclass
class MemoryLenientMetricScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMetricScore]
    order: list[str]

    def find(self, code: str) -> LenientMetricScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMetricScore) -> None:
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

    def list(self) -> list[LenientMetricScore]:
        out: list[LenientMetricScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_metric_score_store() -> LenientMetricScoreStore:
    return MemoryLenientMetricScoreStore(items={}, order=[])


@dataclass
class CachedLenientMetricScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMetricScoreStore
    entries: dict[str, LenientMetricScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMetricScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMetricScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMetricScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMetricScore]:
        return self.inner.list()


def new_cached_lenient_metric_score_store(
    inner: MemoryLenientMetricScoreStore,
    ttl: int,
    clock: Clock,
) -> LenientMetricScoreStore:
    return CachedLenientMetricScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMetricScoreQuery:
    """Selects lenient metric scores. Empty fields match all."""

    category: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMetricScore) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMetricScore]) -> list[LenientMetricScore]:
        matched: list[LenientMetricScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_metric_scores(
    store: LenientMetricScoreStore,
    query: LenientMetricScoreQuery,
) -> list[LenientMetricScore]:
    return query.apply(store.list())


class LenientMetricScoreModifier(Protocol):
    """One step of the lenient metric score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientMetricScore, value: float) -> float: ...


@dataclass
class MinimumLenientMetricScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientMetricScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientMetricScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientMetricScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientMetricScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientMetricScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientMetricScoreRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: LenientMetricScore, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedLenientMetricScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientMetricScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientMetricScoreEngine:
    """Runs the lenient metric score steps in order and keeps a trace of each."""

    steps: list[LenientMetricScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientMetricScore) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[LenientMetricScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_metric_score_engine(flags: Registry) -> LenientMetricScoreEngine:
    return LenientMetricScoreEngine(
        steps=[MinimumLenientMetricScoreAdjuster(minimum=17.9), CapLenientMetricScoreAdjuster(cap=19740.0), TieredLenientMetricScoreAdjuster(bounds=[3040.0, 4389.0, 5831.0, 8116.0], rates=[0.89, 0.83, 1.14, 0.97]), LenientMetricScoreRetriesOffsetAdjuster(weight=1.59), FlaggedLenientMetricScoreAdjuster(flags=flags, flag="lenient-metric-score-batched", percent=-9.8)],
        trace=[],
        floor=1.4,
        ceiling=51068.5,
    )


@dataclass
class LenientMetricScoreReport:
    """Totals of lenient metric scores by category."""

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


def build_lenient_metric_score_report(
    title: str,
    items: list[LenientMetricScore],
    clock: Clock,
) -> LenientMetricScoreReport:
    groups: dict[str, list[LenientMetricScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientMetricScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return LenientMetricScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_metric_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_lenient_metric_score(score: float) -> str:
    """Names the band a lenient metric score score falls in."""
    if score < 69.1:
        return "elevated"
    if score < 84.8:
        return "critical"
    if score < 93.4:
        return "ok"
    if score < 94.1:
        return "watch"
    return "low"


def probe_lenient_metric_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-metric-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_metric_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68912.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68912.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_variant_snapshots_for_score(items: list[WeightedVariantSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_lenient_metric_scores_from_snapshot(items: list[WeightedVariantSnapshot]) -> list[LenientMetricScore]:
    out: list[LenientMetricScore] = []
    for item in items:
        derived = new_lenient_metric_score(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_lenient_metric_score(item: LenientMetricScore) -> float:
    return weighted_variant_snapshot_weight(6, True)


def summarize_pending_experiment_entries_for_score(items: list[PendingExperimentEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_lenient_metric_scores_from_entry(items: list[PendingExperimentEntry]) -> list[LenientMetricScore]:
    out: list[LenientMetricScore] = []
    for item in items:
        derived = new_lenient_metric_score(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_lenient_metric_score(item: LenientMetricScore) -> float:
    return tiered_experiment_threshold_weight(3, True)
