"""Adaptive budget slots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveBudgetSlotStatus(StrEnum):
    """Where a adaptive budget slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveBudgetSlot:
    """The record of a adaptive budget slot and its current status."""

    code: str
    title: str
    ratio: float
    attributes: dict[str, str]
    amount: float
    discount: float
    cost: float
    status: AdaptiveBudgetSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveBudgetSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveBudgetSlotStatus) -> bool:
        match self.status:
            case AdaptiveBudgetSlotStatus.IDLE:
                match next_:
                    case AdaptiveBudgetSlotStatus.WARMING:
                        return True
                return False
            case AdaptiveBudgetSlotStatus.WARMING:
                match next_:
                    case AdaptiveBudgetSlotStatus.READY | AdaptiveBudgetSlotStatus.DRAINING:
                        return True
                return False
            case AdaptiveBudgetSlotStatus.READY:
                return next_ == AdaptiveBudgetSlotStatus.DRAINING or next_ == AdaptiveBudgetSlotStatus.STOPPED
            case AdaptiveBudgetSlotStatus.DRAINING:
                return next_ == AdaptiveBudgetSlotStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveBudgetSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive budget slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(self.discount + self.ratio, 2)

    def copy(self) -> AdaptiveBudgetSlot:
        return AdaptiveBudgetSlot(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            attributes=self.attributes,
            amount=self.amount,
            discount=self.discount,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_budget_slot(code: str, title: str) -> AdaptiveBudgetSlot:
    """Starts a adaptive budget slot in status idle."""
    return AdaptiveBudgetSlot(
        code=code,
        title=title,
        ratio=0.0,
        attributes={},
        amount=0.0,
        discount=0.0,
        cost=0.0,
        status=AdaptiveBudgetSlotStatus.IDLE,
    )


class AdaptiveBudgetSlotRule(Protocol):
    """A rule a adaptive budget slot must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveBudgetSlot) -> list[str]: ...


@dataclass
class AdaptiveBudgetSlotCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveBudgetSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveBudgetSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveBudgetSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class AdaptiveBudgetSlotRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveBudgetSlot) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveBudgetSlotValidator:
    """Runs every rule of a adaptive budget slot."""

    rules: list[AdaptiveBudgetSlotRule]

    def validate(self, item: AdaptiveBudgetSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveBudgetSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveBudgetSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_budget_slot_validator() -> AdaptiveBudgetSlotValidator:
    return AdaptiveBudgetSlotValidator(
        rules=[AdaptiveBudgetSlotCodeLengthRule(max_length=80), AdaptiveBudgetSlotAllowedCodeRule(allowed=["strict"]), AdaptiveBudgetSlotRatioRangeRule(min=4.1, max=3256.3)],
    )


class AdaptiveBudgetSlotStore(Protocol):
    """Keeps adaptive budget slots by code."""

    def find(self, code: str) -> AdaptiveBudgetSlot | None: ...

    def save(self, item: AdaptiveBudgetSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveBudgetSlot]: ...


@dataclass
class MemoryAdaptiveBudgetSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveBudgetSlot]
    order: list[str]

    def find(self, code: str) -> AdaptiveBudgetSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveBudgetSlot) -> None:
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

    def list(self) -> list[AdaptiveBudgetSlot]:
        out: list[AdaptiveBudgetSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_budget_slot_store() -> AdaptiveBudgetSlotStore:
    return MemoryAdaptiveBudgetSlotStore(items={}, order=[])


@dataclass
class CachedAdaptiveBudgetSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveBudgetSlotStore
    entries: dict[str, AdaptiveBudgetSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveBudgetSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveBudgetSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveBudgetSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveBudgetSlot]:
        return self.inner.list()


def new_cached_adaptive_budget_slot_store(
    inner: MemoryAdaptiveBudgetSlotStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveBudgetSlotStore:
    return CachedAdaptiveBudgetSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveBudgetSlotQuery:
    """Selects adaptive budget slots. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveBudgetSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveBudgetSlot]) -> list[AdaptiveBudgetSlot]:
        matched: list[AdaptiveBudgetSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_budget_slots(
    store: AdaptiveBudgetSlotStore,
    query: AdaptiveBudgetSlotQuery,
) -> list[AdaptiveBudgetSlot]:
    return query.apply(store.list())


class AdaptiveBudgetSlotAdjuster(Protocol):
    """One step of the adaptive budget slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveBudgetSlot, value: float) -> float: ...


@dataclass
class RoundingAdaptiveBudgetSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveBudgetSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAdaptiveBudgetSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveBudgetSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveBudgetSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveBudgetSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveBudgetSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveBudgetSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveBudgetSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveBudgetSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleAdaptiveBudgetSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveBudgetSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveBudgetSlotEngine:
    """Runs the adaptive budget slot steps in order and keeps a trace of each."""

    steps: list[AdaptiveBudgetSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveBudgetSlot) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveBudgetSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_budget_slot_engine() -> AdaptiveBudgetSlotEngine:
    return AdaptiveBudgetSlotEngine(
        steps=[RoundingAdaptiveBudgetSlotAdjuster(step=0.25), CapAdaptiveBudgetSlotAdjuster(cap=13743.0), MinimumAdaptiveBudgetSlotAdjuster(minimum=45.3), TieredAdaptiveBudgetSlotAdjuster(bounds=[818.0, 3616.0, 6317.0], rates=[0.91, 1.13, 0.84]), PercentAdaptiveBudgetSlotAdjuster(percent=-16.6), TitleAdaptiveBudgetSlotAdjuster(factors={"online": 0.78})],
        trace=[],
        floor=4.5,
        ceiling=68741.2,
    )


@dataclass
class AdaptiveBudgetSlotView:
    """How screens and exports show a adaptive budget slot."""

    code_text: str
    title_text: str
    ratio: str
    amount_text: str
    discount_text: str
    cost: str
    status_label: str


def to_adaptive_budget_slot_view(item: AdaptiveBudgetSlot) -> AdaptiveBudgetSlotView:
    return AdaptiveBudgetSlotView(
        code_text=truncate(item.code, 40),
        title_text=item.title,
        ratio=format(item.ratio, ".2f"),
        amount_text=format(item.amount, ".2f"),
        discount_text=format(item.discount, ".2f"),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_budget_slot_views(items: list[AdaptiveBudgetSlot]) -> list[AdaptiveBudgetSlotView]:
    views: list[AdaptiveBudgetSlotView] = []
    for item in items:
        views.append(to_adaptive_budget_slot_view(item))
    return views


def sum_adaptive_budget_slot_view(view: AdaptiveBudgetSlotView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_amount = float(view.amount_text)
    parsed_discount = float(view.discount_text)
    return parsed_ratio + parsed_amount + parsed_discount


@dataclass
class AdaptiveBudgetSlotReport:
    """Totals of adaptive budget slots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_adaptive_budget_slot_report(
    title: str,
    items: list[AdaptiveBudgetSlot],
    clock: Clock,
) -> AdaptiveBudgetSlotReport:
    groups: dict[str, list[AdaptiveBudgetSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveBudgetSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return AdaptiveBudgetSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveBudgetSlotDesk:
    """Moves adaptive budget slots through their life cycle and keeps a journal of what it did."""

    store: AdaptiveBudgetSlotStore
    validator: AdaptiveBudgetSlotValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveBudgetSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive budget slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveBudgetSlotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive budget slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveBudgetSlotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive budget slot {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_adaptive_budget_slot_desk(store: AdaptiveBudgetSlotStore, clock: Clock) -> AdaptiveBudgetSlotDesk:
    return AdaptiveBudgetSlotDesk(
        store=store,
        validator=default_adaptive_budget_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_budget_slot_engine(),
    )


def adaptive_budget_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_budget_slot_code(code: str) -> str:
    """Puts a adaptive budget slot code in its canonical ABS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ABS-"):
        return clean
    return f"ABS-{clean.replace(' ', '-')}"


def merge_adaptive_budget_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_budget_slot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
