"""Fallback masking rule allocations: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.tier.purpose_record import classify_purpose_record
from acme_data.domains.governance.purpose.tier.weighted_purpose_rule import WeightedPurposeRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackMaskingRuleAllocationStatus(StrEnum):
    """Where a fallback masking rule allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackMaskingRuleAllocation:
    """A fallback masking rule allocation as the masking rule team keeps it."""

    code: str
    label: str
    minimum: float
    timezone: str
    title: str
    amount: float
    pinned: bool
    partition: str
    notes: str
    status: FallbackMaskingRuleAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMaskingRuleAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackMaskingRuleAllocationStatus) -> bool:
        match self.status:
            case FallbackMaskingRuleAllocationStatus.CREATED:
                return next_ == FallbackMaskingRuleAllocationStatus.RETIRED
            case FallbackMaskingRuleAllocationStatus.VALIDATED:
                return next_ == FallbackMaskingRuleAllocationStatus.PUBLISHED or next_ == FallbackMaskingRuleAllocationStatus.RETIRED
            case FallbackMaskingRuleAllocationStatus.PUBLISHED:
                match next_:
                    case FallbackMaskingRuleAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMaskingRuleAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback masking rule allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(self.amount - self.minimum, 2)

    def copy(self) -> FallbackMaskingRuleAllocation:
        return FallbackMaskingRuleAllocation(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            timezone=self.timezone,
            title=self.title,
            amount=self.amount,
            pinned=self.pinned,
            partition=self.partition,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_masking_rule_allocation(code: str, label: str) -> FallbackMaskingRuleAllocation:
    """Starts a fallback masking rule allocation in status created."""
    return FallbackMaskingRuleAllocation(
        code=code,
        label=label,
        minimum=0.0,
        timezone="",
        title="",
        amount=0.0,
        pinned=False,
        partition="",
        notes="",
        status=FallbackMaskingRuleAllocationStatus.CREATED,
    )


class FallbackMaskingRuleAllocationRule(Protocol):
    """A rule a fallback masking rule allocation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMaskingRuleAllocation) -> list[str]: ...


@dataclass
class FallbackMaskingRuleAllocationMinimumRangeRule:
    min: float
    max: float

    def check(self, item: FallbackMaskingRuleAllocation) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackMaskingRuleAllocationCodeLengthRule:
    max_length: int

    def check(self, item: FallbackMaskingRuleAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMaskingRuleAllocationAllowedNotesRule:
    allowed: list[str]

    def check(self, item: FallbackMaskingRuleAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is too long"]
        return []


@dataclass
class FallbackMaskingRuleAllocationRequiredCodeRule:
    message: str

    def check(self, item: FallbackMaskingRuleAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMaskingRuleAllocationCodePrefixRule:
    prefix: str

    def check(self, item: FallbackMaskingRuleAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackMaskingRuleAllocationValidator:
    """Runs every rule of a fallback masking rule allocation."""

    rules: list[FallbackMaskingRuleAllocationRule]

    def validate(self, item: FallbackMaskingRuleAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackMaskingRuleAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMaskingRuleAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_masking_rule_allocation_validator() -> FallbackMaskingRuleAllocationValidator:
    return FallbackMaskingRuleAllocationValidator(
        rules=[FallbackMaskingRuleAllocationMinimumRangeRule(min=2.8, max=1304.9), FallbackMaskingRuleAllocationCodeLengthRule(max_length=80), FallbackMaskingRuleAllocationAllowedNotesRule(allowed=["manual", "adaptive"]), FallbackMaskingRuleAllocationRequiredCodeRule(message="fallback masking rule allocation needs a value"), FallbackMaskingRuleAllocationCodePrefixRule(prefix="Q")],
    )


class FallbackMaskingRuleAllocationStore(Protocol):
    """Keeps fallback masking rule allocations by code."""

    def find(self, code: str) -> FallbackMaskingRuleAllocation | None: ...

    def save(self, item: FallbackMaskingRuleAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMaskingRuleAllocation]: ...


@dataclass
class MemoryFallbackMaskingRuleAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMaskingRuleAllocation]
    order: list[str]

    def find(self, code: str) -> FallbackMaskingRuleAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMaskingRuleAllocation) -> None:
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

    def list(self) -> list[FallbackMaskingRuleAllocation]:
        out: list[FallbackMaskingRuleAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_masking_rule_allocation_store() -> FallbackMaskingRuleAllocationStore:
    return MemoryFallbackMaskingRuleAllocationStore(items={}, order=[])


@dataclass
class CachedFallbackMaskingRuleAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMaskingRuleAllocationStore
    entries: dict[str, FallbackMaskingRuleAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMaskingRuleAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMaskingRuleAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMaskingRuleAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMaskingRuleAllocation]:
        return self.inner.list()


def new_cached_fallback_masking_rule_allocation_store(
    inner: MemoryFallbackMaskingRuleAllocationStore,
    ttl: int,
    clock: Clock,
) -> FallbackMaskingRuleAllocationStore:
    return CachedFallbackMaskingRuleAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMaskingRuleAllocationQuery:
    """Selects fallback masking rule allocations. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMaskingRuleAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMaskingRuleAllocation]) -> list[FallbackMaskingRuleAllocation]:
        matched: list[FallbackMaskingRuleAllocation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_masking_rule_allocations(
    store: FallbackMaskingRuleAllocationStore,
    query: FallbackMaskingRuleAllocationQuery,
) -> list[FallbackMaskingRuleAllocation]:
    return query.apply(store.list())


class FallbackMaskingRuleAllocationAdjuster(Protocol):
    """One step of the fallback masking rule allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackMaskingRuleAllocation, value: float) -> float: ...


@dataclass
class RoundingFallbackMaskingRuleAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackMaskingRuleAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackMaskingRuleAllocationMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: FallbackMaskingRuleAllocation, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class MinimumFallbackMaskingRuleAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackMaskingRuleAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFallbackMaskingRuleAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackMaskingRuleAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackMaskingRuleAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackMaskingRuleAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentFallbackMaskingRuleAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackMaskingRuleAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackMaskingRuleAllocationEngine:
    """Runs the fallback masking rule allocation steps in order and keeps a trace of each."""

    steps: list[FallbackMaskingRuleAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackMaskingRuleAllocation) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[FallbackMaskingRuleAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_masking_rule_allocation_engine(flags: Registry) -> FallbackMaskingRuleAllocationEngine:
    return FallbackMaskingRuleAllocationEngine(
        steps=[RoundingFallbackMaskingRuleAllocationAdjuster(step=5.0), FallbackMaskingRuleAllocationMinimumOffsetAdjuster(weight=1.31), MinimumFallbackMaskingRuleAllocationAdjuster(minimum=26.3), FlaggedFallbackMaskingRuleAllocationAdjuster(flags=flags, flag="fallback-masking-rule-allocation-rolling", percent=7.3), TieredFallbackMaskingRuleAllocationAdjuster(bounds=[5507.0, 6093.0, 9646.0], rates=[1.02, 1.05, 0.98]), PercentFallbackMaskingRuleAllocationAdjuster(percent=-18.0)],
        trace=[],
        floor=2.0,
        ceiling=44772.1,
    )


@dataclass
class FallbackMaskingRuleAllocationView:
    """How screens and exports show a fallback masking rule allocation."""

    code: str
    label: str
    minimum: str
    timezone: str
    title: str
    amount_text: str
    pinned_text: str
    partition: str
    notes: str
    status_label: str


def to_fallback_masking_rule_allocation_view(
    item: FallbackMaskingRuleAllocation,
) -> FallbackMaskingRuleAllocationView:
    return FallbackMaskingRuleAllocationView(
        code=item.code,
        label=item.label,
        minimum=format(item.minimum, ".2f"),
        timezone=item.timezone,
        title=truncate(item.title, 120),
        amount_text=format(item.amount, ".2f"),
        pinned_text=f"{item.pinned}",
        partition=item.partition,
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_masking_rule_allocation_views(
    items: list[FallbackMaskingRuleAllocation],
) -> list[FallbackMaskingRuleAllocationView]:
    views: list[FallbackMaskingRuleAllocationView] = []
    for item in items:
        views.append(to_fallback_masking_rule_allocation_view(item))
    return views


def sum_fallback_masking_rule_allocation_view(view: FallbackMaskingRuleAllocationView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_amount = float(view.amount_text)
    return parsed_minimum + parsed_amount


@dataclass
class FallbackMaskingRuleAllocationReport:
    """Totals of fallback masking rule allocations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_fallback_masking_rule_allocation_report(
    title: str,
    items: list[FallbackMaskingRuleAllocation],
    clock: Clock,
) -> FallbackMaskingRuleAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return FallbackMaskingRuleAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackMaskingRuleAllocationWorkflow:
    """Moves fallback masking rule allocations through their life cycle and keeps a journal of what it did."""

    store: FallbackMaskingRuleAllocationStore
    validator: FallbackMaskingRuleAllocationValidator
    clock: Clock
    journal: list[str]
    engine: FallbackMaskingRuleAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback masking rule allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackMaskingRuleAllocationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback masking rule allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackMaskingRuleAllocationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback masking rule allocation {code} not found")
        result = self.engine.price(item)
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


def new_fallback_masking_rule_allocation_workflow(
    store: FallbackMaskingRuleAllocationStore,
    clock: Clock,
    flags: Registry,
) -> FallbackMaskingRuleAllocationWorkflow:
    return FallbackMaskingRuleAllocationWorkflow(
        store=store,
        validator=default_fallback_masking_rule_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_masking_rule_allocation_engine(flags),
    )


def fallback_masking_rule_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_fallback_masking_rule_allocation(score: float) -> str:
    """Names the band a fallback masking rule allocation score falls in."""
    if score < 73.3:
        return "high"
    if score < 75.2:
        return "minimal"
    if score < 90.4:
        return "ok"
    return "watch"


def summarize_weighted_purpose_rules_for_allocation(items: list[WeightedPurposeRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_fallback_masking_rule_allocations_from_rule(
    items: list[WeightedPurposeRule],
) -> list[FallbackMaskingRuleAllocation]:
    out: list[FallbackMaskingRuleAllocation] = []
    for item in items:
        derived = new_fallback_masking_rule_allocation(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_fallback_masking_rule_allocation(item: FallbackMaskingRuleAllocation) -> str:
    return classify_purpose_record(item.weighted_load())
