"""Legacy evaluation agreements: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyEvaluationAgreementStatus(StrEnum):
    """Where a legacy evaluation agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyEvaluationAgreement:
    """A legacy evaluation agreement as the evaluation team keeps it."""

    code: str
    label: str
    bytes_scanned: int
    sequence: int
    budget: float
    priority: int
    version: int
    locale: str
    accuracy: float
    job_id: str
    watermark: int
    status: LegacyEvaluationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyEvaluationAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyEvaluationAgreementStatus) -> bool:
        match self.status:
            case LegacyEvaluationAgreementStatus.IDLE:
                return next_ == LegacyEvaluationAgreementStatus.STOPPED
            case LegacyEvaluationAgreementStatus.WARMING:
                return next_ == LegacyEvaluationAgreementStatus.DRAINING
            case LegacyEvaluationAgreementStatus.READY:
                return next_ == LegacyEvaluationAgreementStatus.STOPPED
            case LegacyEvaluationAgreementStatus.DRAINING:
                return next_ == LegacyEvaluationAgreementStatus.STOPPED
        return False

    def move_to(self, next_: LegacyEvaluationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy evaluation agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_total(self) -> float:
        return round(float(self.priority) + float(self.version), 2)

    def copy(self) -> LegacyEvaluationAgreement:
        return LegacyEvaluationAgreement(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            sequence=self.sequence,
            budget=self.budget,
            priority=self.priority,
            version=self.version,
            locale=self.locale,
            accuracy=self.accuracy,
            job_id=self.job_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_evaluation_agreement(code: str, label: str) -> LegacyEvaluationAgreement:
    """Starts a legacy evaluation agreement in status idle."""
    return LegacyEvaluationAgreement(
        code=code,
        label=label,
        bytes_scanned=0,
        sequence=0,
        budget=0.0,
        priority=0,
        version=0,
        locale="",
        accuracy=0.0,
        job_id="",
        watermark=0,
        status=LegacyEvaluationAgreementStatus.IDLE,
    )


class LegacyEvaluationAgreementStore(Protocol):
    """Keeps legacy evaluation agreements by code."""

    def find(self, code: str) -> LegacyEvaluationAgreement | None: ...

    def save(self, item: LegacyEvaluationAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyEvaluationAgreement]: ...


@dataclass
class MemoryLegacyEvaluationAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyEvaluationAgreement]
    order: list[str]

    def find(self, code: str) -> LegacyEvaluationAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyEvaluationAgreement) -> None:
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

    def list(self) -> list[LegacyEvaluationAgreement]:
        out: list[LegacyEvaluationAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_evaluation_agreement_store() -> LegacyEvaluationAgreementStore:
    return MemoryLegacyEvaluationAgreementStore(items={}, order=[])


@dataclass
class CachedLegacyEvaluationAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyEvaluationAgreementStore
    entries: dict[str, LegacyEvaluationAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyEvaluationAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyEvaluationAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyEvaluationAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyEvaluationAgreement]:
        return self.inner.list()


def new_cached_legacy_evaluation_agreement_store(
    inner: MemoryLegacyEvaluationAgreementStore,
    ttl: int,
    clock: Clock,
) -> LegacyEvaluationAgreementStore:
    return CachedLegacyEvaluationAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyEvaluationAgreementQuery:
    """Selects legacy evaluation agreements. Empty fields match all."""

    locale: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyEvaluationAgreement) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyEvaluationAgreement]) -> list[LegacyEvaluationAgreement]:
        matched: list[LegacyEvaluationAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_evaluation_agreements(
    store: LegacyEvaluationAgreementStore,
    query: LegacyEvaluationAgreementQuery,
) -> list[LegacyEvaluationAgreement]:
    return query.apply(store.list())


class LegacyEvaluationAgreementFactor(Protocol):
    """One step of the legacy evaluation agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyEvaluationAgreement, value: float) -> float: ...


@dataclass
class PercentLegacyEvaluationAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyEvaluationAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyEvaluationAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyEvaluationAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleLegacyEvaluationAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: LegacyEvaluationAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyEvaluationAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyEvaluationAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyEvaluationAgreementBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: LegacyEvaluationAgreement, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class LegacyEvaluationAgreementEngine:
    """Runs the legacy evaluation agreement steps in order and keeps a trace of each."""

    steps: list[LegacyEvaluationAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyEvaluationAgreement) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyEvaluationAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_evaluation_agreement_engine() -> LegacyEvaluationAgreementEngine:
    return LegacyEvaluationAgreementEngine(
        steps=[PercentLegacyEvaluationAgreementAdjuster(percent=7.4), TieredLegacyEvaluationAgreementAdjuster(bounds=[5513.0, 8265.0], rates=[0.99, 1.2]), LocaleLegacyEvaluationAgreementAdjuster(factors={"central": 0.77}), RoundingLegacyEvaluationAgreementAdjuster(step=0.05), LegacyEvaluationAgreementBudgetOffsetAdjuster(weight=1.73)],
        trace=[],
        floor=0.9,
        ceiling=79367.3,
    )


@dataclass
class LegacyEvaluationAgreementReport:
    """Totals of legacy evaluation agreements by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_legacy_evaluation_agreement_report(
    title: str,
    items: list[LegacyEvaluationAgreement],
    clock: Clock,
) -> LegacyEvaluationAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyEvaluationAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_evaluation_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90670.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90670.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_evaluation_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_legacy_evaluation_agreement_code(code: str) -> str:
    """Puts a legacy evaluation agreement code in its canonical LEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LEA-"):
        return clean
    return f"LEA-{clean.replace(' ', '-')}"


def classify_legacy_evaluation_agreement(score: float) -> str:
    """Names the band a legacy evaluation agreement score falls in."""
    if score < 56.3:
        return "critical"
    if score < 98.5:
        return "watch"
    return "elevated"
