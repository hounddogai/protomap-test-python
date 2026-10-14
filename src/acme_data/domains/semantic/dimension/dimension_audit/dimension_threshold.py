"""Dimension thresholds: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionThresholdStatus(StrEnum):
    """Where a dimension threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DimensionThreshold:
    """A dimension threshold as the dimension team keeps it."""

    code: str
    label: str
    duration_minutes: int
    watermark: int
    quantity: int
    bytes_scanned: int
    drift: float
    model_id: str
    summary: str
    budget: float
    notes: str
    status: DimensionThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionThresholdStatus) -> bool:
        match self.status:
            case DimensionThresholdStatus.REQUESTED:
                return next_ == DimensionThresholdStatus.GRANTED
            case DimensionThresholdStatus.GRANTED:
                return next_ == DimensionThresholdStatus.REVOKED
            case DimensionThresholdStatus.REVOKED:
                return next_ == DimensionThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: DimensionThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'dimension threshold'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.bytes_scanned) * float(self.duration_minutes), 2)

    def copy(self) -> DimensionThreshold:
        return DimensionThreshold(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            watermark=self.watermark,
            quantity=self.quantity,
            bytes_scanned=self.bytes_scanned,
            drift=self.drift,
            model_id=self.model_id,
            summary=self.summary,
            budget=self.budget,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dimension_threshold(code: str, label: str) -> DimensionThreshold:
    """Starts a dimension threshold in status requested."""
    return DimensionThreshold(
        code=code,
        label=label,
        duration_minutes=0,
        watermark=0,
        quantity=0,
        bytes_scanned=0,
        drift=0.0,
        model_id="",
        summary="",
        budget=0.0,
        notes="",
        status=DimensionThresholdStatus.REQUESTED,
    )


class DimensionThresholdRule(Protocol):
    """A rule a dimension threshold must pass. Check returns its problems, or none."""

    def check(self, item: DimensionThreshold) -> list[str]: ...


@dataclass
class DimensionThresholdQuantityRangeRule:
    min: int
    max: int

    def check(self, item: DimensionThreshold) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class DimensionThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DimensionThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class DimensionThresholdLabelLengthRule:
    max_length: int

    def check(self, item: DimensionThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionThresholdValidator:
    """Runs every rule of a dimension threshold."""

    rules: list[DimensionThresholdRule]

    def validate(self, item: DimensionThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_threshold_validator() -> DimensionThresholdValidator:
    return DimensionThresholdValidator(
        rules=[DimensionThresholdQuantityRangeRule(min=32, max=1000), DimensionThresholdAllowedCodeRule(allowed=["tiered", "strict"]), DimensionThresholdLabelLengthRule(max_length=16)],
    )


class DimensionThresholdStore(Protocol):
    """Keeps dimension thresholds by code."""

    def find(self, code: str) -> DimensionThreshold | None: ...

    def save(self, item: DimensionThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionThreshold]: ...


@dataclass
class MemoryDimensionThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionThreshold]
    order: list[str]

    def find(self, code: str) -> DimensionThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionThreshold) -> None:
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

    def list(self) -> list[DimensionThreshold]:
        out: list[DimensionThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_threshold_store() -> DimensionThresholdStore:
    return MemoryDimensionThresholdStore(items={}, order=[])


@dataclass
class CachedDimensionThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionThresholdStore
    entries: dict[str, DimensionThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionThreshold]:
        return self.inner.list()


def new_cached_dimension_threshold_store(
    inner: MemoryDimensionThresholdStore,
    ttl: int,
    clock: Clock,
) -> DimensionThresholdStore:
    return CachedDimensionThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DimensionThresholdQuery:
    """Selects dimension thresholds. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionThreshold]) -> list[DimensionThreshold]:
        matched: list[DimensionThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_thresholds(
    store: DimensionThresholdStore,
    query: DimensionThresholdQuery,
) -> list[DimensionThreshold]:
    return query.apply(store.list())


class DimensionThresholdModifier(Protocol):
    """One step of the dimension threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionThreshold, value: float) -> float: ...


@dataclass
class RoundingDimensionThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DimensionThresholdDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: DimensionThreshold, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class FlaggedDimensionThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDimensionThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DimensionThresholdEngine:
    """Runs the dimension threshold steps in order and keeps a trace of each."""

    steps: list[DimensionThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DimensionThreshold) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[DimensionThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dimension_threshold_engine(flags: Registry) -> DimensionThresholdEngine:
    return DimensionThresholdEngine(
        steps=[RoundingDimensionThresholdAdjuster(step=0.25), DimensionThresholdDriftOffsetAdjuster(weight=0.48), FlaggedDimensionThresholdAdjuster(flags=flags, flag="dimension-threshold-weighted", percent=8.7), MinimumDimensionThresholdAdjuster(minimum=1.4)],
        trace=[],
        floor=4.7,
        ceiling=36709.5,
    )


@dataclass
class DimensionThresholdView:
    """How screens and exports show a dimension threshold."""

    code: str
    label: str
    duration_minutes: str
    watermark: str
    quantity_text: str
    bytes_scanned: str
    drift_text: str
    model_id: str
    summary: str
    budget: str
    notes_text: str
    status_label: str


def to_dimension_threshold_view(item: DimensionThreshold) -> DimensionThresholdView:
    return DimensionThresholdView(
        code=item.code,
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        watermark=str(item.watermark),
        quantity_text=str(item.quantity),
        bytes_scanned=str(item.bytes_scanned),
        drift_text=format(item.drift, ".2f"),
        model_id=item.model_id,
        summary=truncate(item.summary, 120),
        budget=format(item.budget, ".2f"),
        notes_text=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_dimension_threshold_views(items: list[DimensionThreshold]) -> list[DimensionThresholdView]:
    views: list[DimensionThresholdView] = []
    for item in items:
        views.append(to_dimension_threshold_view(item))
    return views


def sum_dimension_threshold_view(view: DimensionThresholdView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_watermark = int(view.watermark)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_duration_minutes) + float(parsed_watermark) + float(parsed_quantity)


@dataclass
class DimensionThresholdReport:
    """Totals of dimension thresholds by label."""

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


def build_dimension_threshold_report(
    title: str,
    items: list[DimensionThreshold],
    clock: Clock,
) -> DimensionThresholdReport:
    groups: dict[str, list[DimensionThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return DimensionThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dimension_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dimension_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
