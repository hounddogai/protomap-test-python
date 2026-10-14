"""Tag policy allocations: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.window.classification_entry import (
    normalize_classification_entry_code,
)
from acme_data.domains.catalogops.classification.window.rolling_classification_window import (
    RollingClassificationWindow,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicyAllocationStatus(StrEnum):
    """Where a tag policy allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TagPolicyAllocation:
    """A tag policy allocation as the tag policy team keeps it."""

    code: str
    label: str
    reviewer: str
    channel: str
    minimum: float
    created_at: int
    quantity: int
    status: TagPolicyAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TagPolicyAllocationStatus) -> bool:
        match self.status:
            case TagPolicyAllocationStatus.PROPOSED:
                return next_ == TagPolicyAllocationStatus.APPROVED or next_ == TagPolicyAllocationStatus.REJECTED
            case TagPolicyAllocationStatus.APPROVED:
                match next_:
                    case TagPolicyAllocationStatus.REJECTED | TagPolicyAllocationStatus.WITHDRAWN:
                        return True
                return False
            case TagPolicyAllocationStatus.REJECTED:
                match next_:
                    case TagPolicyAllocationStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_volume(self) -> float:
        return round(self.minimum + float(self.created_at), 2)

    def copy(self) -> TagPolicyAllocation:
        return TagPolicyAllocation(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            channel=self.channel,
            minimum=self.minimum,
            created_at=self.created_at,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tag_policy_allocation(code: str, label: str) -> TagPolicyAllocation:
    """Starts a tag policy allocation in status proposed."""
    return TagPolicyAllocation(
        code=code,
        label=label,
        reviewer="",
        channel="",
        minimum=0.0,
        created_at=0,
        quantity=0,
        status=TagPolicyAllocationStatus.PROPOSED,
    )


class TagPolicyAllocationRule(Protocol):
    """A rule a tag policy allocation must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyAllocation) -> list[str]: ...


@dataclass
class TagPolicyAllocationRequiredChannelRule:
    message: str

    def check(self, item: TagPolicyAllocation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyAllocationQuantityRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyAllocation) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyAllocationCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyAllocationRequiredLabelRule:
    message: str

    def check(self, item: TagPolicyAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyAllocationMinimumRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyAllocation) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyAllocationRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyAllocationValidator:
    """Runs every rule of a tag policy allocation."""

    rules: list[TagPolicyAllocationRule]

    def validate(self, item: TagPolicyAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_allocation_validator() -> TagPolicyAllocationValidator:
    return TagPolicyAllocationValidator(
        rules=[TagPolicyAllocationRequiredChannelRule(message="tag policy allocation needs an entry"), TagPolicyAllocationQuantityRangeRule(min=255, max=3600), TagPolicyAllocationCodePrefixRule(prefix="REF"), TagPolicyAllocationRequiredLabelRule(message="tag policy allocation needs an entry"), TagPolicyAllocationMinimumRangeRule(min=1.0, max=2480.9), TagPolicyAllocationRequiredCodeRule(message="tag policy allocation needs this field")],
    )


class TagPolicyAllocationStore(Protocol):
    """Keeps tag policy allocations by code."""

    def find(self, code: str) -> TagPolicyAllocation | None: ...

    def save(self, item: TagPolicyAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyAllocation]: ...


@dataclass
class MemoryTagPolicyAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyAllocation]
    order: list[str]

    def find(self, code: str) -> TagPolicyAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyAllocation) -> None:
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

    def list(self) -> list[TagPolicyAllocation]:
        out: list[TagPolicyAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_allocation_store() -> TagPolicyAllocationStore:
    return MemoryTagPolicyAllocationStore(items={}, order=[])


@dataclass
class CachedTagPolicyAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyAllocationStore
    entries: dict[str, TagPolicyAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyAllocation]:
        return self.inner.list()


def new_cached_tag_policy_allocation_store(
    inner: MemoryTagPolicyAllocationStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyAllocationStore:
    return CachedTagPolicyAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TagPolicyAllocationQuery:
    """Selects tag policy allocations. Empty fields match all."""

    channel: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyAllocation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyAllocation]) -> list[TagPolicyAllocation]:
        matched: list[TagPolicyAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_allocations(
    store: TagPolicyAllocationStore,
    query: TagPolicyAllocationQuery,
) -> list[TagPolicyAllocation]:
    return query.apply(store.list())


class TagPolicyAllocationModifier(Protocol):
    """One step of the tag policy allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyAllocation, value: float) -> float: ...


@dataclass
class ChannelTagPolicyAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: TagPolicyAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTagPolicyAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTagPolicyAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTagPolicyAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedTagPolicyAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTagPolicyAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TagPolicyAllocationEngine:
    """Runs the tag policy allocation steps in order and keeps a trace of each."""

    steps: list[TagPolicyAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TagPolicyAllocation) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicyAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tag_policy_allocation_engine(flags: Registry) -> TagPolicyAllocationEngine:
    return TagPolicyAllocationEngine(
        steps=[ChannelTagPolicyAllocationAdjuster(factors={"west": 1.37, "north": 0.79}), PercentTagPolicyAllocationAdjuster(percent=-22.6), MinimumTagPolicyAllocationAdjuster(minimum=35.6), TieredTagPolicyAllocationAdjuster(bounds=[1650.0, 6184.0, 6477.0, 9554.0], rates=[1.13, 1.05, 0.99, 1.11]), FlaggedTagPolicyAllocationAdjuster(flags=flags, flag="tag-policy-allocation-adaptive", percent=1.8), CapTagPolicyAllocationAdjuster(cap=25550.0)],
        trace=[],
        floor=1.1,
        ceiling=65359.9,
    )


@dataclass
class TagPolicyAllocationView:
    """How screens and exports show a tag policy allocation."""

    code_text: str
    label: str
    reviewer: str
    channel: str
    minimum: str
    created_at_text: str
    quantity: str
    status_label: str


def to_tag_policy_allocation_view(item: TagPolicyAllocation) -> TagPolicyAllocationView:
    return TagPolicyAllocationView(
        code_text=item.code,
        label=truncate(item.label, 40),
        reviewer=item.reviewer,
        channel=truncate(item.channel, 64),
        minimum=format(item.minimum, ".2f"),
        created_at_text=str(item.created_at),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_allocation_views(items: list[TagPolicyAllocation]) -> list[TagPolicyAllocationView]:
    views: list[TagPolicyAllocationView] = []
    for item in items:
        views.append(to_tag_policy_allocation_view(item))
    return views


def sum_tag_policy_allocation_view(view: TagPolicyAllocationView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_created_at = int(view.created_at_text)
    parsed_quantity = int(view.quantity)
    return parsed_minimum + float(parsed_created_at) + float(parsed_quantity)


@dataclass
class TagPolicyAllocationReport:
    """Totals of tag policy allocations by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_tag_policy_allocation_report(
    title: str,
    items: list[TagPolicyAllocation],
    clock: Clock,
) -> TagPolicyAllocationReport:
    groups: dict[str, list[TagPolicyAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TagPolicyAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return TagPolicyAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tag_policy_allocation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def tag_policy_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_classification_windows_for_allocation(
    items: list[RollingClassificationWindow],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_tag_policy_allocations_from_window(
    items: list[RollingClassificationWindow],
) -> list[TagPolicyAllocation]:
    out: list[TagPolicyAllocation] = []
    for item in items:
        derived = new_tag_policy_allocation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_tag_policy_allocation(item: TagPolicyAllocation) -> str:
    return normalize_classification_entry_code(item.code)
