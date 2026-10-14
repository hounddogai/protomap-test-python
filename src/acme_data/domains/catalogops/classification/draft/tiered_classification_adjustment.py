"""Tiered classification adjustments: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.quota.global_glossary_term_quota import GlobalGlossaryTermQuota
from acme_data.domains.catalogops.glossary_term.quota.glossary_term_reservation import (
    classify_glossary_term_reservation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredClassificationAdjustmentStatus(StrEnum):
    """Where a tiered classification adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredClassificationAdjustment:
    """A tiered classification adjustment as the classification team keeps it."""

    code: str
    name: str
    source: str
    description: str
    sequence: int
    cost: float
    checksum: str
    amount: float
    reviewer: str
    status: TieredClassificationAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredClassificationAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredClassificationAdjustmentStatus) -> bool:
        match self.status:
            case TieredClassificationAdjustmentStatus.IDLE:
                match next_:
                    case TieredClassificationAdjustmentStatus.WARMING:
                        return True
                return False
            case TieredClassificationAdjustmentStatus.WARMING:
                return next_ == TieredClassificationAdjustmentStatus.STOPPED
            case TieredClassificationAdjustmentStatus.READY:
                return next_ == TieredClassificationAdjustmentStatus.DRAINING or next_ == TieredClassificationAdjustmentStatus.STOPPED
            case TieredClassificationAdjustmentStatus.DRAINING:
                match next_:
                    case TieredClassificationAdjustmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredClassificationAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered classification adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered classification adjustment'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.sequence) - self.amount, 2)

    def copy(self) -> TieredClassificationAdjustment:
        return TieredClassificationAdjustment(
            code=self.code,
            name=self.name,
            source=self.source,
            description=self.description,
            sequence=self.sequence,
            cost=self.cost,
            checksum=self.checksum,
            amount=self.amount,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_classification_adjustment(code: str, name: str) -> TieredClassificationAdjustment:
    """Starts a tiered classification adjustment in status idle."""
    return TieredClassificationAdjustment(
        code=code,
        name=name,
        source="",
        description="",
        sequence=0,
        cost=0.0,
        checksum="",
        amount=0.0,
        reviewer="",
        status=TieredClassificationAdjustmentStatus.IDLE,
    )


class TieredClassificationAdjustmentRule(Protocol):
    """A rule a tiered classification adjustment must pass. Check returns its problems, or none."""

    def check(self, item: TieredClassificationAdjustment) -> list[str]: ...


@dataclass
class TieredClassificationAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: TieredClassificationAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredClassificationAdjustmentSourceLengthRule:
    max_length: int

    def check(self, item: TieredClassificationAdjustment) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredClassificationAdjustmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: TieredClassificationAdjustment) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class TieredClassificationAdjustmentCostRangeRule:
    min: float
    max: float

    def check(self, item: TieredClassificationAdjustment) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredClassificationAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: TieredClassificationAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredClassificationAdjustmentValidator:
    """Runs every rule of a tiered classification adjustment."""

    rules: list[TieredClassificationAdjustmentRule]

    def validate(self, item: TieredClassificationAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredClassificationAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredClassificationAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_classification_adjustment_validator() -> TieredClassificationAdjustmentValidator:
    return TieredClassificationAdjustmentValidator(
        rules=[TieredClassificationAdjustmentCodePrefixRule(prefix="REF"), TieredClassificationAdjustmentSourceLengthRule(max_length=120), TieredClassificationAdjustmentSequenceRangeRule(min=120, max=86400), TieredClassificationAdjustmentCostRangeRule(min=4.2, max=1627.3), TieredClassificationAdjustmentNameLengthRule(max_length=255)],
    )


class TieredClassificationAdjustmentStore(Protocol):
    """Keeps tiered classification adjustments by code."""

    def find(self, code: str) -> TieredClassificationAdjustment | None: ...

    def save(self, item: TieredClassificationAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredClassificationAdjustment]: ...


@dataclass
class MemoryTieredClassificationAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredClassificationAdjustment]
    order: list[str]

    def find(self, code: str) -> TieredClassificationAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredClassificationAdjustment) -> None:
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

    def list(self) -> list[TieredClassificationAdjustment]:
        out: list[TieredClassificationAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_classification_adjustment_store() -> TieredClassificationAdjustmentStore:
    return MemoryTieredClassificationAdjustmentStore(items={}, order=[])


@dataclass
class CachedTieredClassificationAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredClassificationAdjustmentStore
    entries: dict[str, TieredClassificationAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredClassificationAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredClassificationAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredClassificationAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredClassificationAdjustment]:
        return self.inner.list()


def new_cached_tiered_classification_adjustment_store(
    inner: MemoryTieredClassificationAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> TieredClassificationAdjustmentStore:
    return CachedTieredClassificationAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredClassificationAdjustmentQuery:
    """Selects tiered classification adjustments. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredClassificationAdjustment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredClassificationAdjustment]) -> list[TieredClassificationAdjustment]:
        matched: list[TieredClassificationAdjustment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_classification_adjustments(
    store: TieredClassificationAdjustmentStore,
    query: TieredClassificationAdjustmentQuery,
) -> list[TieredClassificationAdjustment]:
    return query.apply(store.list())


class TieredClassificationAdjustmentStep(Protocol):
    """One step of the tiered classification adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredClassificationAdjustment, value: float) -> float: ...


@dataclass
class FlaggedTieredClassificationAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredClassificationAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceTieredClassificationAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: TieredClassificationAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTieredClassificationAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredClassificationAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredClassificationAdjustmentEngine:
    """Runs the tiered classification adjustment steps in order and keeps a trace of each."""

    steps: list[TieredClassificationAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredClassificationAdjustment) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredClassificationAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_classification_adjustment_engine(flags: Registry) -> TieredClassificationAdjustmentEngine:
    return TieredClassificationAdjustmentEngine(
        steps=[FlaggedTieredClassificationAdjustmentAdjuster(flags=flags, flag="tiered-classification-adjustment-scheduled", percent=9.1), SourceTieredClassificationAdjustmentAdjuster(factors={"retail": 0.82, "west": 1.09, "central": 1.27}), RoundingTieredClassificationAdjustmentAdjuster(step=0.5)],
        trace=[],
        floor=2.6,
        ceiling=20485.7,
    )


@dataclass
class TieredClassificationAdjustmentView:
    """How screens and exports show a tiered classification adjustment."""

    code: str
    name: str
    source_text: str
    description: str
    sequence: str
    cost: str
    checksum: str
    amount_text: str
    reviewer_text: str
    status_label: str


def to_tiered_classification_adjustment_view(
    item: TieredClassificationAdjustment,
) -> TieredClassificationAdjustmentView:
    return TieredClassificationAdjustmentView(
        code=item.code,
        name=item.name,
        source_text=truncate(item.source, 80),
        description=item.description,
        sequence=str(item.sequence),
        cost=format(item.cost, ".2f"),
        checksum=item.checksum,
        amount_text=format(item.amount, ".2f"),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_classification_adjustment_views(
    items: list[TieredClassificationAdjustment],
) -> list[TieredClassificationAdjustmentView]:
    views: list[TieredClassificationAdjustmentView] = []
    for item in items:
        views.append(to_tiered_classification_adjustment_view(item))
    return views


def sum_tiered_classification_adjustment_view(view: TieredClassificationAdjustmentView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_cost = float(view.cost)
    parsed_amount = float(view.amount_text)
    return float(parsed_sequence) + parsed_cost + parsed_amount


@dataclass
class TieredClassificationAdjustmentReport:
    """Totals of tiered classification adjustments by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_tiered_classification_adjustment_report(
    title: str,
    items: list[TieredClassificationAdjustment],
    clock: Clock,
) -> TieredClassificationAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredClassificationAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredClassificationAdjustmentDesk:
    """Moves tiered classification adjustments through their life cycle and keeps a journal of what it did."""

    store: TieredClassificationAdjustmentStore
    validator: TieredClassificationAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: TieredClassificationAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered classification adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredClassificationAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered classification adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredClassificationAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered classification adjustment {code} not found")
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


def new_tiered_classification_adjustment_desk(
    store: TieredClassificationAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> TieredClassificationAdjustmentDesk:
    return TieredClassificationAdjustmentDesk(
        store=store,
        validator=default_tiered_classification_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_classification_adjustment_engine(flags),
    )


def tiered_classification_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79001.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79001.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_tiered_classification_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-classification-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_tiered_classification_adjustment(score: float) -> str:
    """Names the band a tiered classification adjustment score falls in."""
    if score < 8.3:
        return "critical"
    if score < 89.0:
        return "minimal"
    return "low"


def summarize_global_glossary_term_quotas_for_adjustment(items: list[GlobalGlossaryTermQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_tiered_classification_adjustments_from_quota(
    items: list[GlobalGlossaryTermQuota],
) -> list[TieredClassificationAdjustment]:
    out: list[TieredClassificationAdjustment] = []
    for item in items:
        derived = new_tiered_classification_adjustment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_tiered_classification_adjustment_extra(item: TieredClassificationAdjustment) -> str:
    return classify_glossary_term_reservation(item.adjusted_total())
