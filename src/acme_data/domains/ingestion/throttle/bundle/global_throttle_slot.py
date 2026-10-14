"""Global throttle slots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalThrottleSlotStatus(StrEnum):
    """Where a global throttle slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalThrottleSlot:
    """A global throttle slot as the throttle team keeps it."""

    code: str
    title: str
    discount: float
    weight: float
    ends_at: int
    status: GlobalThrottleSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalThrottleSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalThrottleSlotStatus) -> bool:
        match self.status:
            case GlobalThrottleSlotStatus.OPEN:
                match next_:
                    case GlobalThrottleSlotStatus.ARCHIVED:
                        return True
                return False
            case GlobalThrottleSlotStatus.IN_REVIEW:
                match next_:
                    case GlobalThrottleSlotStatus.RESOLVED:
                        return True
                return False
            case GlobalThrottleSlotStatus.RESOLVED:
                return next_ == GlobalThrottleSlotStatus.ARCHIVED
            case GlobalThrottleSlotStatus.REOPENED:
                match next_:
                    case GlobalThrottleSlotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalThrottleSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global throttle slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_value(self) -> float:
        return round(self.discount - float(self.ends_at), 2)

    def copy(self) -> GlobalThrottleSlot:
        return GlobalThrottleSlot(
            code=self.code,
            title=self.title,
            discount=self.discount,
            weight=self.weight,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_throttle_slot(code: str, title: str) -> GlobalThrottleSlot:
    """Starts a global throttle slot in status open."""
    return GlobalThrottleSlot(
        code=code,
        title=title,
        discount=0.0,
        weight=0.0,
        ends_at=0,
        status=GlobalThrottleSlotStatus.OPEN,
    )


class GlobalThrottleSlotRule(Protocol):
    """A rule a global throttle slot must pass. Check returns its problems, or none."""

    def check(self, item: GlobalThrottleSlot) -> list[str]: ...


@dataclass
class GlobalThrottleSlotWeightRangeRule:
    min: float
    max: float

    def check(self, item: GlobalThrottleSlot) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalThrottleSlotCodePrefixRule:
    prefix: str

    def check(self, item: GlobalThrottleSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalThrottleSlotDiscountRangeRule:
    min: float
    max: float

    def check(self, item: GlobalThrottleSlot) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class GlobalThrottleSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalThrottleSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class GlobalThrottleSlotValidator:
    """Runs every rule of a global throttle slot."""

    rules: list[GlobalThrottleSlotRule]

    def validate(self, item: GlobalThrottleSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalThrottleSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalThrottleSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_throttle_slot_validator() -> GlobalThrottleSlotValidator:
    return GlobalThrottleSlotValidator(
        rules=[GlobalThrottleSlotWeightRangeRule(min=7.0, max=445.1), GlobalThrottleSlotCodePrefixRule(prefix="REF"), GlobalThrottleSlotDiscountRangeRule(min=9.0, max=2335.1), GlobalThrottleSlotAllowedCodeRule(allowed=["lenient", "scheduled"])],
    )


class GlobalThrottleSlotStore(Protocol):
    """Keeps global throttle slots by code."""

    def find(self, code: str) -> GlobalThrottleSlot | None: ...

    def save(self, item: GlobalThrottleSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalThrottleSlot]: ...


@dataclass
class MemoryGlobalThrottleSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalThrottleSlot]
    order: list[str]

    def find(self, code: str) -> GlobalThrottleSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalThrottleSlot) -> None:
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

    def list(self) -> list[GlobalThrottleSlot]:
        out: list[GlobalThrottleSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_throttle_slot_store() -> GlobalThrottleSlotStore:
    return MemoryGlobalThrottleSlotStore(items={}, order=[])


@dataclass
class CachedGlobalThrottleSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalThrottleSlotStore
    entries: dict[str, GlobalThrottleSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalThrottleSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalThrottleSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalThrottleSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalThrottleSlot]:
        return self.inner.list()


def new_cached_global_throttle_slot_store(
    inner: MemoryGlobalThrottleSlotStore,
    ttl: int,
    clock: Clock,
) -> GlobalThrottleSlotStore:
    return CachedGlobalThrottleSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalThrottleSlotQuery:
    """Selects global throttle slots. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalThrottleSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalThrottleSlot]) -> list[GlobalThrottleSlot]:
        matched: list[GlobalThrottleSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_throttle_slots(
    store: GlobalThrottleSlotStore,
    query: GlobalThrottleSlotQuery,
) -> list[GlobalThrottleSlot]:
    return query.apply(store.list())


class GlobalThrottleSlotAdjuster(Protocol):
    """One step of the global throttle slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalThrottleSlot, value: float) -> float: ...


@dataclass
class FlaggedGlobalThrottleSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalThrottleSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalThrottleSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalThrottleSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleGlobalThrottleSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalThrottleSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalThrottleSlotDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: GlobalThrottleSlot, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class PercentGlobalThrottleSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalThrottleSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalThrottleSlotEngine:
    """Runs the global throttle slot steps in order and keeps a trace of each."""

    steps: list[GlobalThrottleSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalThrottleSlot) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalThrottleSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_throttle_slot_engine(flags: Registry) -> GlobalThrottleSlotEngine:
    return GlobalThrottleSlotEngine(
        steps=[FlaggedGlobalThrottleSlotAdjuster(flags=flags, flag="global-throttle-slot-pending", percent=6.5), RoundingGlobalThrottleSlotAdjuster(step=0.5), TitleGlobalThrottleSlotAdjuster(factors={"retail": 1.35, "south": 1.09}), GlobalThrottleSlotDiscountOffsetAdjuster(weight=1.14), PercentGlobalThrottleSlotAdjuster(percent=18.0)],
        trace=[],
        floor=2.1,
        ceiling=5184.0,
    )


@dataclass
class GlobalThrottleSlotView:
    """How screens and exports show a global throttle slot."""

    code: str
    title_text: str
    discount_text: str
    weight: str
    ends_at: str
    status_label: str


def to_global_throttle_slot_view(item: GlobalThrottleSlot) -> GlobalThrottleSlotView:
    return GlobalThrottleSlotView(
        code=item.code,
        title_text=truncate(item.title, 80),
        discount_text=format(item.discount, ".2f"),
        weight=format(item.weight, ".2f"),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_throttle_slot_views(items: list[GlobalThrottleSlot]) -> list[GlobalThrottleSlotView]:
    views: list[GlobalThrottleSlotView] = []
    for item in items:
        views.append(to_global_throttle_slot_view(item))
    return views


def sum_global_throttle_slot_view(view: GlobalThrottleSlotView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_weight = float(view.weight)
    parsed_ends_at = int(view.ends_at)
    return parsed_discount + parsed_weight + float(parsed_ends_at)


@dataclass
class GlobalThrottleSlotReport:
    """Totals of global throttle slots by title."""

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


def build_global_throttle_slot_report(
    title: str,
    items: list[GlobalThrottleSlot],
    clock: Clock,
) -> GlobalThrottleSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalThrottleSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalThrottleSlotCoordinator:
    """Moves global throttle slots through their life cycle and keeps a journal of what it did."""

    store: GlobalThrottleSlotStore
    validator: GlobalThrottleSlotValidator
    clock: Clock
    journal: list[str]
    engine: GlobalThrottleSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global throttle slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalThrottleSlotStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global throttle slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalThrottleSlotStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global throttle slot {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_global_throttle_slot_coordinator(
    store: GlobalThrottleSlotStore,
    clock: Clock,
    flags: Registry,
) -> GlobalThrottleSlotCoordinator:
    return GlobalThrottleSlotCoordinator(
        store=store,
        validator=default_global_throttle_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_global_throttle_slot_engine(flags),
    )


def merge_global_throttle_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_throttle_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_global_throttle_slot_code(code: str) -> str:
    """Puts a global throttle slot code in its canonical GTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTS-"):
        return clean
    return f"GTS-{clean.replace(' ', '-')}"
