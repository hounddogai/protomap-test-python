"""Manual analysis agreements: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualAnalysisAgreementStatus(StrEnum):
    """Where a manual analysis agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualAnalysisAgreement:
    """A manual analysis agreement as the analysis team keeps it."""

    code: str
    name: str
    ceiling: float
    sequence: int
    external_ref: str
    capacity: int
    margin: float
    unit: str
    archived: bool
    limit: int
    status: ManualAnalysisAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAnalysisAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualAnalysisAgreementStatus) -> bool:
        match self.status:
            case ManualAnalysisAgreementStatus.CREATED:
                return next_ == ManualAnalysisAgreementStatus.VALIDATED
            case ManualAnalysisAgreementStatus.VALIDATED:
                match next_:
                    case ManualAnalysisAgreementStatus.RETIRED:
                        return True
                return False
            case ManualAnalysisAgreementStatus.PUBLISHED:
                return next_ == ManualAnalysisAgreementStatus.RETIRED
        return False

    def move_to(self, next_: ManualAnalysisAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual analysis agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(float(self.limit) * float(self.sequence), 2)

    def copy(self) -> ManualAnalysisAgreement:
        return ManualAnalysisAgreement(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            sequence=self.sequence,
            external_ref=self.external_ref,
            capacity=self.capacity,
            margin=self.margin,
            unit=self.unit,
            archived=self.archived,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_analysis_agreement(code: str, name: str) -> ManualAnalysisAgreement:
    """Starts a manual analysis agreement in status created."""
    return ManualAnalysisAgreement(
        code=code,
        name=name,
        ceiling=0.0,
        sequence=0,
        external_ref="",
        capacity=0,
        margin=0.0,
        unit="",
        archived=False,
        limit=0,
        status=ManualAnalysisAgreementStatus.CREATED,
    )


class ManualAnalysisAgreementStore(Protocol):
    """Keeps manual analysis agreements by code."""

    def find(self, code: str) -> ManualAnalysisAgreement | None: ...

    def save(self, item: ManualAnalysisAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAnalysisAgreement]: ...


@dataclass
class MemoryManualAnalysisAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAnalysisAgreement]
    order: list[str]

    def find(self, code: str) -> ManualAnalysisAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAnalysisAgreement) -> None:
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

    def list(self) -> list[ManualAnalysisAgreement]:
        out: list[ManualAnalysisAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_analysis_agreement_store() -> ManualAnalysisAgreementStore:
    return MemoryManualAnalysisAgreementStore(items={}, order=[])


@dataclass
class CachedManualAnalysisAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAnalysisAgreementStore
    entries: dict[str, ManualAnalysisAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAnalysisAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAnalysisAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAnalysisAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAnalysisAgreement]:
        return self.inner.list()


def new_cached_manual_analysis_agreement_store(
    inner: MemoryManualAnalysisAgreementStore,
    ttl: int,
    clock: Clock,
) -> ManualAnalysisAgreementStore:
    return CachedManualAnalysisAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAnalysisAgreementQuery:
    """Selects manual analysis agreements. Empty fields match all."""

    unit: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAnalysisAgreement) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAnalysisAgreement]) -> list[ManualAnalysisAgreement]:
        matched: list[ManualAnalysisAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_analysis_agreements(
    store: ManualAnalysisAgreementStore,
    query: ManualAnalysisAgreementQuery,
) -> list[ManualAnalysisAgreement]:
    return query.apply(store.list())


class ManualAnalysisAgreementModifier(Protocol):
    """One step of the manual analysis agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualAnalysisAgreement, value: float) -> float: ...


@dataclass
class MinimumManualAnalysisAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualAnalysisAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitManualAnalysisAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ManualAnalysisAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentManualAnalysisAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualAnalysisAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualAnalysisAgreementEngine:
    """Runs the manual analysis agreement steps in order and keeps a trace of each."""

    steps: list[ManualAnalysisAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualAnalysisAgreement) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualAnalysisAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_analysis_agreement_engine() -> ManualAnalysisAgreementEngine:
    return ManualAnalysisAgreementEngine(
        steps=[MinimumManualAnalysisAgreementAdjuster(minimum=14.8), UnitManualAnalysisAgreementAdjuster(factors={"retail": 1.01}), PercentManualAnalysisAgreementAdjuster(percent=8.9)],
        trace=[],
        floor=4.0,
        ceiling=36473.7,
    )


@dataclass
class ManualAnalysisAgreementView:
    """How screens and exports show a manual analysis agreement."""

    code_text: str
    name: str
    ceiling: str
    sequence_text: str
    external_ref: str
    capacity_text: str
    margin: str
    unit: str
    archived: str
    limit_text: str
    status_label: str


def to_manual_analysis_agreement_view(item: ManualAnalysisAgreement) -> ManualAnalysisAgreementView:
    return ManualAnalysisAgreementView(
        code_text=item.code,
        name=item.name,
        ceiling=format(item.ceiling, ".2f"),
        sequence_text=str(item.sequence),
        external_ref=item.external_ref,
        capacity_text=str(item.capacity),
        margin=format(item.margin, ".2f"),
        unit=item.unit,
        archived=f"{item.archived}",
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_manual_analysis_agreement_views(items: list[ManualAnalysisAgreement]) -> list[ManualAnalysisAgreementView]:
    views: list[ManualAnalysisAgreementView] = []
    for item in items:
        views.append(to_manual_analysis_agreement_view(item))
    return views


def sum_manual_analysis_agreement_view(view: ManualAnalysisAgreementView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_sequence = int(view.sequence_text)
    parsed_capacity = int(view.capacity_text)
    return parsed_ceiling + float(parsed_sequence) + float(parsed_capacity)


@dataclass
class ManualAnalysisAgreementReport:
    """Totals of manual analysis agreements by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_manual_analysis_agreement_report(
    title: str,
    items: list[ManualAnalysisAgreement],
    clock: Clock,
) -> ManualAnalysisAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualAnalysisAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_manual_analysis_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-analysis-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_analysis_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64352.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64352.0:
            break
        spent += amount
        accepted += 1
    return accepted
