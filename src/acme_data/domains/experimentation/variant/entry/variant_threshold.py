"""Variant thresholds: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class VariantThresholdStatus(StrEnum):
    """Where a variant threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class VariantThreshold:
    """A variant threshold as the variant team keeps it."""

    code: str
    label: str
    capacity: int
    cost: float
    checksum: str
    duration_minutes: int
    status: VariantThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: VariantThresholdStatus) -> bool:
        match self.status:
            case VariantThresholdStatus.PLANNED:
                return next_ == VariantThresholdStatus.CANCELLED
            case VariantThresholdStatus.SCHEDULED:
                return next_ == VariantThresholdStatus.IN_PROGRESS or next_ == VariantThresholdStatus.COMPLETED
            case VariantThresholdStatus.IN_PROGRESS:
                match next_:
                    case VariantThresholdStatus.CANCELLED:
                        return True
                return False
            case VariantThresholdStatus.COMPLETED:
                return next_ == VariantThresholdStatus.CANCELLED
        return False

    def move_to(self, next_: VariantThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'variant threshold'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.duration_minutes) * float(self.capacity), 2)

    def copy(self) -> VariantThreshold:
        return VariantThreshold(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            cost=self.cost,
            checksum=self.checksum,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_variant_threshold(code: str, label: str) -> VariantThreshold:
    """Starts a variant threshold in status planned."""
    return VariantThreshold(
        code=code,
        label=label,
        capacity=0,
        cost=0.0,
        checksum="",
        duration_minutes=0,
        status=VariantThresholdStatus.PLANNED,
    )


class VariantThresholdRule(Protocol):
    """A rule a variant threshold must pass. Check returns its problems, or none."""

    def check(self, item: VariantThreshold) -> list[str]: ...


@dataclass
class VariantThresholdCodeLengthRule:
    max_length: int

    def check(self, item: VariantThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantThresholdRequiredChecksumRule:
    message: str

    def check(self, item: VariantThreshold) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantThresholdCostRangeRule:
    min: float
    max: float

    def check(self, item: VariantThreshold) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantThresholdRequiredCodeRule:
    message: str

    def check(self, item: VariantThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantThresholdChecksumLengthRule:
    max_length: int

    def check(self, item: VariantThreshold) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantThresholdLabelLengthRule:
    max_length: int

    def check(self, item: VariantThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantThresholdValidator:
    """Runs every rule of a variant threshold."""

    rules: list[VariantThresholdRule]

    def validate(self, item: VariantThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_threshold_validator() -> VariantThresholdValidator:
    return VariantThresholdValidator(
        rules=[VariantThresholdCodeLengthRule(max_length=255), VariantThresholdRequiredChecksumRule(message="variant threshold needs a value"), VariantThresholdCostRangeRule(min=0.9, max=230.7), VariantThresholdRequiredCodeRule(message="variant threshold needs a value"), VariantThresholdChecksumLengthRule(max_length=16), VariantThresholdLabelLengthRule(max_length=64)],
    )


class VariantThresholdStore(Protocol):
    """Keeps variant thresholds by code."""

    def find(self, code: str) -> VariantThreshold | None: ...

    def save(self, item: VariantThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantThreshold]: ...


@dataclass
class MemoryVariantThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantThreshold]
    order: list[str]

    def find(self, code: str) -> VariantThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantThreshold) -> None:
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

    def list(self) -> list[VariantThreshold]:
        out: list[VariantThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_threshold_store() -> VariantThresholdStore:
    return MemoryVariantThresholdStore(items={}, order=[])


@dataclass
class CachedVariantThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantThresholdStore
    entries: dict[str, VariantThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantThreshold]:
        return self.inner.list()


def new_cached_variant_threshold_store(
    inner: MemoryVariantThresholdStore,
    ttl: int,
    clock: Clock,
) -> VariantThresholdStore:
    return CachedVariantThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantThresholdQuery:
    """Selects variant thresholds. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantThreshold]) -> list[VariantThreshold]:
        matched: list[VariantThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_thresholds(store: VariantThresholdStore, query: VariantThresholdQuery) -> list[VariantThreshold]:
    return query.apply(store.list())


class VariantThresholdModifier(Protocol):
    """One step of the variant threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantThreshold, value: float) -> float: ...


@dataclass
class MinimumVariantThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedVariantThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelVariantThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: VariantThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingVariantThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredVariantThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapVariantThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class VariantThresholdEngine:
    """Runs the variant threshold steps in order and keeps a trace of each."""

    steps: list[VariantThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: VariantThreshold) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[VariantThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_variant_threshold_engine(flags: Registry) -> VariantThresholdEngine:
    return VariantThresholdEngine(
        steps=[MinimumVariantThresholdAdjuster(minimum=35.5), FlaggedVariantThresholdAdjuster(flags=flags, flag="variant-threshold-default", percent=-3.5), LabelVariantThresholdAdjuster(factors={"west": 0.83}), RoundingVariantThresholdAdjuster(step=0.25), TieredVariantThresholdAdjuster(bounds=[1384.0, 9680.0], rates=[1.07, 1.03]), CapVariantThresholdAdjuster(cap=17084.0)],
        trace=[],
        floor=1.4,
        ceiling=3419.6,
    )


@dataclass
class VariantThresholdReport:
    """Totals of variant thresholds by label."""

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


def build_variant_threshold_report(
    title: str,
    items: list[VariantThreshold],
    clock: Clock,
) -> VariantThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return VariantThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def variant_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51327.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51327.0:
            break
        spent += amount
        accepted += 1
    return accepted


def variant_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_variant_threshold_code(code: str) -> str:
    """Puts a variant threshold code in its canonical VT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VT-"):
        return clean
    return f"VT-{clean.replace(' ', '-')}"


def variant_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
