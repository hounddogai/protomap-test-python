"""Seasonal masking rule allocations: the record, its validation rules, stores, calculation, views, reports, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalMaskingRuleAllocationStatus(StrEnum):
    """Where a seasonal masking rule allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalMaskingRuleAllocation:
    """One seasonal masking rule allocation, with what the planners need to act on it."""

    code: str
    label: str
    freshness_hours: int
    amount: float
    attributes: dict[str, str]
    source: str
    status: SeasonalMaskingRuleAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMaskingRuleAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMaskingRuleAllocationStatus) -> bool:
        match self.status:
            case SeasonalMaskingRuleAllocationStatus.CREATED:
                return next_ == SeasonalMaskingRuleAllocationStatus.VALIDATED
            case SeasonalMaskingRuleAllocationStatus.VALIDATED:
                return next_ == SeasonalMaskingRuleAllocationStatus.PUBLISHED or next_ == SeasonalMaskingRuleAllocationStatus.RETIRED
            case SeasonalMaskingRuleAllocationStatus.PUBLISHED:
                return next_ == SeasonalMaskingRuleAllocationStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalMaskingRuleAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal masking rule allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(self.amount - float(self.freshness_hours), 2)

    def copy(self) -> SeasonalMaskingRuleAllocation:
        return SeasonalMaskingRuleAllocation(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            attributes=self.attributes,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_masking_rule_allocation(code: str, label: str) -> SeasonalMaskingRuleAllocation:
    """Starts a seasonal masking rule allocation in status created."""
    return SeasonalMaskingRuleAllocation(
        code=code,
        label=label,
        freshness_hours=0,
        amount=0.0,
        attributes={},
        source="",
        status=SeasonalMaskingRuleAllocationStatus.CREATED,
    )


class SeasonalMaskingRuleAllocationRule(Protocol):
    """A rule a seasonal masking rule allocation must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMaskingRuleAllocation) -> list[str]: ...


@dataclass
class SeasonalMaskingRuleAllocationAmountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalMaskingRuleAllocation) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalMaskingRuleAllocationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalMaskingRuleAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class SeasonalMaskingRuleAllocationCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalMaskingRuleAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalMaskingRuleAllocationRequiredSourceRule:
    message: str

    def check(self, item: SeasonalMaskingRuleAllocation) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMaskingRuleAllocationLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalMaskingRuleAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMaskingRuleAllocationRequiredLabelRule:
    message: str

    def check(self, item: SeasonalMaskingRuleAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMaskingRuleAllocationValidator:
    """Runs every rule of a seasonal masking rule allocation."""

    rules: list[SeasonalMaskingRuleAllocationRule]

    def validate(self, item: SeasonalMaskingRuleAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalMaskingRuleAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMaskingRuleAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_masking_rule_allocation_validator() -> SeasonalMaskingRuleAllocationValidator:
    return SeasonalMaskingRuleAllocationValidator(
        rules=[SeasonalMaskingRuleAllocationAmountRangeRule(min=5.5, max=3320.1), SeasonalMaskingRuleAllocationAllowedCodeRule(allowed=[]), SeasonalMaskingRuleAllocationCodePrefixRule(prefix="Q"), SeasonalMaskingRuleAllocationRequiredSourceRule(message="seasonal masking rule allocation needs a value"), SeasonalMaskingRuleAllocationLabelLengthRule(max_length=3600), SeasonalMaskingRuleAllocationRequiredLabelRule(message="seasonal masking rule allocation needs this field")],
    )


class SeasonalMaskingRuleAllocationStore(Protocol):
    """Keeps seasonal masking rule allocations by code."""

    def find(self, code: str) -> SeasonalMaskingRuleAllocation | None: ...

    def save(self, item: SeasonalMaskingRuleAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMaskingRuleAllocation]: ...


@dataclass
class MemorySeasonalMaskingRuleAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMaskingRuleAllocation]
    order: list[str]

    def find(self, code: str) -> SeasonalMaskingRuleAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMaskingRuleAllocation) -> None:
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

    def list(self) -> list[SeasonalMaskingRuleAllocation]:
        out: list[SeasonalMaskingRuleAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_masking_rule_allocation_store() -> SeasonalMaskingRuleAllocationStore:
    return MemorySeasonalMaskingRuleAllocationStore(items={}, order=[])


@dataclass
class CachedSeasonalMaskingRuleAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMaskingRuleAllocationStore
    entries: dict[str, SeasonalMaskingRuleAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMaskingRuleAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMaskingRuleAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMaskingRuleAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMaskingRuleAllocation]:
        return self.inner.list()


def new_cached_seasonal_masking_rule_allocation_store(
    inner: MemorySeasonalMaskingRuleAllocationStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMaskingRuleAllocationStore:
    return CachedSeasonalMaskingRuleAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMaskingRuleAllocationQuery:
    """Selects seasonal masking rule allocations. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMaskingRuleAllocation) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMaskingRuleAllocation]) -> list[SeasonalMaskingRuleAllocation]:
        matched: list[SeasonalMaskingRuleAllocation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_masking_rule_allocations(
    store: SeasonalMaskingRuleAllocationStore,
    query: SeasonalMaskingRuleAllocationQuery,
) -> list[SeasonalMaskingRuleAllocation]:
    return query.apply(store.list())


class SeasonalMaskingRuleAllocationFactor(Protocol):
    """One step of the seasonal masking rule allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMaskingRuleAllocation, value: float) -> float: ...


@dataclass
class TieredSeasonalMaskingRuleAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalMaskingRuleAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalMaskingRuleAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalMaskingRuleAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalMaskingRuleAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalMaskingRuleAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalMaskingRuleAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalMaskingRuleAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalMaskingRuleAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalMaskingRuleAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalMaskingRuleAllocationEngine:
    """Runs the seasonal masking rule allocation steps in order and keeps a trace of each."""

    steps: list[SeasonalMaskingRuleAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalMaskingRuleAllocation) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[SeasonalMaskingRuleAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_masking_rule_allocation_engine() -> SeasonalMaskingRuleAllocationEngine:
    return SeasonalMaskingRuleAllocationEngine(
        steps=[TieredSeasonalMaskingRuleAllocationAdjuster(bounds=[2128.0, 5750.0], rates=[1.05, 1.07]), RoundingSeasonalMaskingRuleAllocationAdjuster(step=0.5), PercentSeasonalMaskingRuleAllocationAdjuster(percent=-0.4), MinimumSeasonalMaskingRuleAllocationAdjuster(minimum=15.7), CapSeasonalMaskingRuleAllocationAdjuster(cap=26817.0)],
        trace=[],
        floor=4.3,
        ceiling=91490.9,
    )


@dataclass
class SeasonalMaskingRuleAllocationView:
    """How screens and exports show a seasonal masking rule allocation."""

    code: str
    label: str
    freshness_hours: str
    amount: str
    source_text: str
    status_label: str


def to_seasonal_masking_rule_allocation_view(
    item: SeasonalMaskingRuleAllocation,
) -> SeasonalMaskingRuleAllocationView:
    return SeasonalMaskingRuleAllocationView(
        code=item.code,
        label=truncate(item.label, 40),
        freshness_hours=str(item.freshness_hours),
        amount=format(item.amount, ".2f"),
        source_text=truncate(item.source, 80),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_masking_rule_allocation_views(
    items: list[SeasonalMaskingRuleAllocation],
) -> list[SeasonalMaskingRuleAllocationView]:
    views: list[SeasonalMaskingRuleAllocationView] = []
    for item in items:
        views.append(to_seasonal_masking_rule_allocation_view(item))
    return views


def sum_seasonal_masking_rule_allocation_view(view: SeasonalMaskingRuleAllocationView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_amount = float(view.amount)
    return float(parsed_freshness_hours) + parsed_amount


@dataclass
class SeasonalMaskingRuleAllocationReport:
    """Totals of seasonal masking rule allocations by source."""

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


def build_seasonal_masking_rule_allocation_report(
    title: str,
    items: list[SeasonalMaskingRuleAllocation],
    clock: Clock,
) -> SeasonalMaskingRuleAllocationReport:
    groups: dict[str, list[SeasonalMaskingRuleAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalMaskingRuleAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return SeasonalMaskingRuleAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_seasonal_masking_rule_allocation_code(code: str) -> str:
    """Puts a seasonal masking rule allocation code in its canonical SMRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMRA-"):
        return clean
    return f"SMRA-{clean.replace(' ', '-')}"


def seasonal_masking_rule_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16162.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16162.0:
            break
        spent += amount
        accepted += 1
    return accepted
