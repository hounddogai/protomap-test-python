"""Budget cycles: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.ledger.chargeback_entry import ChargebackEntry
from acme_data.domains.costops.chargeback.ledger.tiered_chargeback_ledger import classify_tiered_chargeback_ledger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class BudgetCycleStatus(StrEnum):
    """Where a budget cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BudgetCycle:
    """The record of a budget cycle and its current status."""

    code: str
    title: str
    country: str
    channel: str
    maximum: float
    limit: int
    segment: str
    ratio: float
    status: BudgetCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BudgetCycleStatus) -> bool:
        match self.status:
            case BudgetCycleStatus.CREATED:
                return next_ == BudgetCycleStatus.VALIDATED
            case BudgetCycleStatus.VALIDATED:
                match next_:
                    case BudgetCycleStatus.PUBLISHED:
                        return True
                return False
            case BudgetCycleStatus.PUBLISHED:
                return next_ == BudgetCycleStatus.RETIRED
        return False

    def move_to(self, next_: BudgetCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.ratio - float(self.limit), 2)

    def copy(self) -> BudgetCycle:
        return BudgetCycle(
            code=self.code,
            title=self.title,
            country=self.country,
            channel=self.channel,
            maximum=self.maximum,
            limit=self.limit,
            segment=self.segment,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_budget_cycle(code: str, title: str) -> BudgetCycle:
    """Starts a budget cycle in status created."""
    return BudgetCycle(
        code=code,
        title=title,
        country="",
        channel="",
        maximum=0.0,
        limit=0,
        segment="",
        ratio=0.0,
        status=BudgetCycleStatus.CREATED,
    )


class BudgetCycleRule(Protocol):
    """A rule a budget cycle must pass. Check returns its problems, or none."""

    def check(self, item: BudgetCycle) -> list[str]: ...


@dataclass
class BudgetCycleCodePrefixRule:
    prefix: str

    def check(self, item: BudgetCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetCycleLimitRangeRule:
    min: int
    max: int

    def check(self, item: BudgetCycle) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class BudgetCycleRequiredCodeRule:
    message: str

    def check(self, item: BudgetCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetCycleRequiredTitleRule:
    message: str

    def check(self, item: BudgetCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetCycleRequiredCountryRule:
    message: str

    def check(self, item: BudgetCycle) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BudgetCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class BudgetCycleValidator:
    """Runs every rule of a budget cycle."""

    rules: list[BudgetCycleRule]

    def validate(self, item: BudgetCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_cycle_validator() -> BudgetCycleValidator:
    return BudgetCycleValidator(
        rules=[BudgetCycleCodePrefixRule(prefix="ACM"), BudgetCycleLimitRangeRule(min=255, max=86400), BudgetCycleRequiredCodeRule(message="budget cycle needs an entry"), BudgetCycleRequiredTitleRule(message="budget cycle needs this field"), BudgetCycleRequiredCountryRule(message="budget cycle needs an entry"), BudgetCycleAllowedCodeRule(allowed=["capped", "strict", "global"])],
    )


class BudgetCycleStore(Protocol):
    """Keeps budget cycles by code."""

    def find(self, code: str) -> BudgetCycle | None: ...

    def save(self, item: BudgetCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetCycle]: ...


@dataclass
class MemoryBudgetCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetCycle]
    order: list[str]

    def find(self, code: str) -> BudgetCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetCycle) -> None:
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

    def list(self) -> list[BudgetCycle]:
        out: list[BudgetCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_cycle_store() -> BudgetCycleStore:
    return MemoryBudgetCycleStore(items={}, order=[])


@dataclass
class CachedBudgetCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetCycleStore
    entries: dict[str, BudgetCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetCycle]:
        return self.inner.list()


def new_cached_budget_cycle_store(inner: MemoryBudgetCycleStore, ttl: int, clock: Clock) -> BudgetCycleStore:
    return CachedBudgetCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetCycleQuery:
    """Selects budget cycles. Empty fields match all."""

    country: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetCycle) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetCycle]) -> list[BudgetCycle]:
        matched: list[BudgetCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_cycles(store: BudgetCycleStore, query: BudgetCycleQuery) -> list[BudgetCycle]:
    return query.apply(store.list())


class BudgetCycleModifier(Protocol):
    """One step of the budget cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetCycle, value: float) -> float: ...


@dataclass
class BudgetCycleRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: BudgetCycle, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class TieredBudgetCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBudgetCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBudgetCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedBudgetCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBudgetCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BudgetCycleEngine:
    """Runs the budget cycle steps in order and keeps a trace of each."""

    steps: list[BudgetCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BudgetCycle) -> float:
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

    def evaluate_all(self, items: list[BudgetCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_budget_cycle_engine(flags: Registry) -> BudgetCycleEngine:
    return BudgetCycleEngine(
        steps=[BudgetCycleRatioOffsetAdjuster(weight=0.64), TieredBudgetCycleAdjuster(bounds=[705.0, 4094.0, 8835.0], rates=[0.94, 1.16, 1.05]), CapBudgetCycleAdjuster(cap=17776.0), RoundingBudgetCycleAdjuster(step=0.5), FlaggedBudgetCycleAdjuster(flags=flags, flag="budget-cycle-default", percent=7.1), PercentBudgetCycleAdjuster(percent=-10.2)],
        trace=[],
        floor=4.5,
        ceiling=28197.7,
    )


@dataclass
class BudgetCycleView:
    """How screens and exports show a budget cycle."""

    code: str
    title: str
    country: str
    channel_text: str
    maximum: str
    limit_text: str
    segment: str
    ratio: str
    status_label: str


def to_budget_cycle_view(item: BudgetCycle) -> BudgetCycleView:
    return BudgetCycleView(
        code=item.code,
        title=item.title,
        country=item.country,
        channel_text=truncate(item.channel, 64),
        maximum=format(item.maximum, ".2f"),
        limit_text=str(item.limit),
        segment=item.segment,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_budget_cycle_views(items: list[BudgetCycle]) -> list[BudgetCycleView]:
    views: list[BudgetCycleView] = []
    for item in items:
        views.append(to_budget_cycle_view(item))
    return views


def sum_budget_cycle_view(view: BudgetCycleView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_limit = int(view.limit_text)
    parsed_ratio = float(view.ratio)
    return parsed_maximum + float(parsed_limit) + parsed_ratio


def normalize_budget_cycle_code(code: str) -> str:
    """Puts a budget cycle code in its canonical BC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BC-"):
        return clean
    return f"BC-{clean.replace(' ', '-')}"


def budget_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_chargeback_entries_for_cycle(items: list[ChargebackEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_budget_cycles_from_entry(items: list[ChargebackEntry]) -> list[BudgetCycle]:
    out: list[BudgetCycle] = []
    for item in items:
        derived = new_budget_cycle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_budget_cycle(item: BudgetCycle) -> str:
    return classify_tiered_chargeback_ledger(item.effective_total())
