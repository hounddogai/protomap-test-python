"""Default budget agreements: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultBudgetAgreementStatus(StrEnum):
    """Where a default budget agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultBudgetAgreement:
    """The record of a default budget agreement and its current status."""

    code: str
    name: str
    retries: int
    ratio: float
    margin: float
    notes: str
    ends_at: int
    maximum: float
    unit: str
    status: DefaultBudgetAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultBudgetAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultBudgetAgreementStatus) -> bool:
        match self.status:
            case DefaultBudgetAgreementStatus.PLANNED:
                match next_:
                    case DefaultBudgetAgreementStatus.IN_PROGRESS:
                        return True
                return False
            case DefaultBudgetAgreementStatus.SCHEDULED:
                return next_ == DefaultBudgetAgreementStatus.CANCELLED
            case DefaultBudgetAgreementStatus.IN_PROGRESS:
                return next_ == DefaultBudgetAgreementStatus.COMPLETED or next_ == DefaultBudgetAgreementStatus.CANCELLED
            case DefaultBudgetAgreementStatus.COMPLETED:
                match next_:
                    case DefaultBudgetAgreementStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultBudgetAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default budget agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(float(self.retries) * float(self.ends_at), 2)

    def copy(self) -> DefaultBudgetAgreement:
        return DefaultBudgetAgreement(
            code=self.code,
            name=self.name,
            retries=self.retries,
            ratio=self.ratio,
            margin=self.margin,
            notes=self.notes,
            ends_at=self.ends_at,
            maximum=self.maximum,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_default_budget_agreement(code: str, name: str) -> DefaultBudgetAgreement:
    """Starts a default budget agreement in status planned."""
    return DefaultBudgetAgreement(
        code=code,
        name=name,
        retries=0,
        ratio=0.0,
        margin=0.0,
        notes="",
        ends_at=0,
        maximum=0.0,
        unit="",
        status=DefaultBudgetAgreementStatus.PLANNED,
    )


class DefaultBudgetAgreementRule(Protocol):
    """A rule a default budget agreement must pass. Check returns its problems, or none."""

    def check(self, item: DefaultBudgetAgreement) -> list[str]: ...


@dataclass
class DefaultBudgetAgreementUnitLengthRule:
    max_length: int

    def check(self, item: DefaultBudgetAgreement) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultBudgetAgreementNotesLengthRule:
    max_length: int

    def check(self, item: DefaultBudgetAgreement) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultBudgetAgreementCodePrefixRule:
    prefix: str

    def check(self, item: DefaultBudgetAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultBudgetAgreementValidator:
    """Runs every rule of a default budget agreement."""

    rules: list[DefaultBudgetAgreementRule]

    def validate(self, item: DefaultBudgetAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultBudgetAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultBudgetAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_budget_agreement_validator() -> DefaultBudgetAgreementValidator:
    return DefaultBudgetAgreementValidator(
        rules=[DefaultBudgetAgreementUnitLengthRule(max_length=1000), DefaultBudgetAgreementNotesLengthRule(max_length=86400), DefaultBudgetAgreementCodePrefixRule(prefix="OPS")],
    )


class DefaultBudgetAgreementStore(Protocol):
    """Keeps default budget agreements by code."""

    def find(self, code: str) -> DefaultBudgetAgreement | None: ...

    def save(self, item: DefaultBudgetAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultBudgetAgreement]: ...


@dataclass
class MemoryDefaultBudgetAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultBudgetAgreement]
    order: list[str]

    def find(self, code: str) -> DefaultBudgetAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultBudgetAgreement) -> None:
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

    def list(self) -> list[DefaultBudgetAgreement]:
        out: list[DefaultBudgetAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_budget_agreement_store() -> DefaultBudgetAgreementStore:
    return MemoryDefaultBudgetAgreementStore(items={}, order=[])


@dataclass
class CachedDefaultBudgetAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultBudgetAgreementStore
    entries: dict[str, DefaultBudgetAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultBudgetAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultBudgetAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultBudgetAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultBudgetAgreement]:
        return self.inner.list()


def new_cached_default_budget_agreement_store(
    inner: MemoryDefaultBudgetAgreementStore,
    ttl: int,
    clock: Clock,
) -> DefaultBudgetAgreementStore:
    return CachedDefaultBudgetAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultBudgetAgreementQuery:
    """Selects default budget agreements. Empty fields match all."""

    unit: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultBudgetAgreement) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultBudgetAgreement]) -> list[DefaultBudgetAgreement]:
        matched: list[DefaultBudgetAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_budget_agreements(
    store: DefaultBudgetAgreementStore,
    query: DefaultBudgetAgreementQuery,
) -> list[DefaultBudgetAgreement]:
    return query.apply(store.list())


class DefaultBudgetAgreementFactor(Protocol):
    """One step of the default budget agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultBudgetAgreement, value: float) -> float: ...


@dataclass
class MinimumDefaultBudgetAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultBudgetAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultBudgetAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultBudgetAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultBudgetAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultBudgetAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultBudgetAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultBudgetAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultBudgetAgreementRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: DefaultBudgetAgreement, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class UnitDefaultBudgetAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: DefaultBudgetAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultBudgetAgreementEngine:
    """Runs the default budget agreement steps in order and keeps a trace of each."""

    steps: list[DefaultBudgetAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultBudgetAgreement) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultBudgetAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_budget_agreement_engine(flags: Registry) -> DefaultBudgetAgreementEngine:
    return DefaultBudgetAgreementEngine(
        steps=[MinimumDefaultBudgetAgreementAdjuster(minimum=35.6), PercentDefaultBudgetAgreementAdjuster(percent=-17.8), FlaggedDefaultBudgetAgreementAdjuster(flags=flags, flag="default-budget-agreement-adaptive", percent=3.0), TieredDefaultBudgetAgreementAdjuster(bounds=[5612.0, 7792.0, 8069.0], rates=[0.84, 1.06, 0.84]), DefaultBudgetAgreementRetriesOffsetAdjuster(weight=1.19), UnitDefaultBudgetAgreementAdjuster(factors={"online": 0.91, "central": 0.75, "west": 1.11})],
        trace=[],
        floor=4.8,
        ceiling=80376.3,
    )


@dataclass
class DefaultBudgetAgreementView:
    """How screens and exports show a default budget agreement."""

    code_text: str
    name: str
    retries_text: str
    ratio: str
    margin: str
    notes: str
    ends_at_text: str
    maximum: str
    unit_text: str
    status_label: str


def to_default_budget_agreement_view(item: DefaultBudgetAgreement) -> DefaultBudgetAgreementView:
    return DefaultBudgetAgreementView(
        code_text=item.code,
        name=item.name,
        retries_text=str(item.retries),
        ratio=format(item.ratio, ".2f"),
        margin=format(item.margin, ".2f"),
        notes=truncate(item.notes, 80),
        ends_at_text=str(item.ends_at),
        maximum=format(item.maximum, ".2f"),
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_default_budget_agreement_views(items: list[DefaultBudgetAgreement]) -> list[DefaultBudgetAgreementView]:
    views: list[DefaultBudgetAgreementView] = []
    for item in items:
        views.append(to_default_budget_agreement_view(item))
    return views


def sum_default_budget_agreement_view(view: DefaultBudgetAgreementView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_ratio = float(view.ratio)
    parsed_margin = float(view.margin)
    return float(parsed_retries) + parsed_ratio + parsed_margin


@dataclass
class DefaultBudgetAgreementReport:
    """Totals of default budget agreements by unit."""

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


def build_default_budget_agreement_report(
    title: str,
    items: list[DefaultBudgetAgreement],
    clock: Clock,
) -> DefaultBudgetAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultBudgetAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultBudgetAgreementCoordinator:
    """Moves default budget agreements through their life cycle and keeps a journal of what it did."""

    store: DefaultBudgetAgreementStore
    validator: DefaultBudgetAgreementValidator
    clock: Clock
    journal: list[str]
    engine: DefaultBudgetAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default budget agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultBudgetAgreementStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default budget agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultBudgetAgreementStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default budget agreement {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_budget_agreement_coordinator(
    store: DefaultBudgetAgreementStore,
    clock: Clock,
    flags: Registry,
) -> DefaultBudgetAgreementCoordinator:
    return DefaultBudgetAgreementCoordinator(
        store=store,
        validator=default_default_budget_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_default_budget_agreement_engine(flags),
    )


def classify_default_budget_agreement(score: float) -> str:
    """Names the band a default budget agreement score falls in."""
    if score < 45.9:
        return "ok"
    if score < 72.7:
        return "high"
    if score < 90.3:
        return "critical"
    if score < 98.0:
        return "elevated"
    return "minimal"


def default_budget_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def default_budget_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
