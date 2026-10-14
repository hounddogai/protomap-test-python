"""Cell run thresholds: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CellRunThresholdStatus(StrEnum):
    """Where a cell run threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CellRunThreshold:
    """One cell run threshold, with what the planners need to act on it."""

    code: str
    title: str
    floor_value: float
    sequence: int
    tags: list[str]
    quantity: int
    status: CellRunThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CellRunThresholdStatus) -> bool:
        match self.status:
            case CellRunThresholdStatus.OPEN:
                return next_ == CellRunThresholdStatus.ARCHIVED
            case CellRunThresholdStatus.IN_REVIEW:
                match next_:
                    case CellRunThresholdStatus.RESOLVED:
                        return True
                return False
            case CellRunThresholdStatus.RESOLVED:
                match next_:
                    case CellRunThresholdStatus.REOPENED | CellRunThresholdStatus.ARCHIVED:
                        return True
                return False
            case CellRunThresholdStatus.REOPENED:
                return next_ == CellRunThresholdStatus.ARCHIVED
        return False

    def move_to(self, next_: CellRunThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cell run threshold'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.sequence) - float(self.quantity), 2)

    def copy(self) -> CellRunThreshold:
        return CellRunThreshold(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            sequence=self.sequence,
            tags=self.tags,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cell_run_threshold(code: str, title: str) -> CellRunThreshold:
    """Starts a cell run threshold in status open."""
    return CellRunThreshold(
        code=code,
        title=title,
        floor_value=0.0,
        sequence=0,
        tags=[],
        quantity=0,
        status=CellRunThresholdStatus.OPEN,
    )


class CellRunThresholdRule(Protocol):
    """A rule a cell run threshold must pass. Check returns its problems, or none."""

    def check(self, item: CellRunThreshold) -> list[str]: ...


@dataclass
class CellRunThresholdRequiredCodeRule:
    message: str

    def check(self, item: CellRunThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunThresholdTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: CellRunThreshold) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class CellRunThresholdFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CellRunThreshold) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class CellRunThresholdSequenceRangeRule:
    min: int
    max: int

    def check(self, item: CellRunThreshold) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunThresholdRequiredTitleRule:
    message: str

    def check(self, item: CellRunThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunThresholdQuantityRangeRule:
    min: int
    max: int

    def check(self, item: CellRunThreshold) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class CellRunThresholdValidator:
    """Runs every rule of a cell run threshold."""

    rules: list[CellRunThresholdRule]

    def validate(self, item: CellRunThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_threshold_validator() -> CellRunThresholdValidator:
    return CellRunThresholdValidator(
        rules=[CellRunThresholdRequiredCodeRule(message="cell run threshold needs an entry"), CellRunThresholdTagsLimitRule(max_count=32, banned=["tiered"]), CellRunThresholdFloorValueRangeRule(min=5.6, max=3731.0), CellRunThresholdSequenceRangeRule(min=16, max=86400), CellRunThresholdRequiredTitleRule(message="cell run threshold needs a value"), CellRunThresholdQuantityRangeRule(min=80, max=86400)],
    )


class CellRunThresholdStore(Protocol):
    """Keeps cell run thresholds by code."""

    def find(self, code: str) -> CellRunThreshold | None: ...

    def save(self, item: CellRunThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunThreshold]: ...


@dataclass
class MemoryCellRunThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunThreshold]
    order: list[str]

    def find(self, code: str) -> CellRunThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunThreshold) -> None:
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

    def list(self) -> list[CellRunThreshold]:
        out: list[CellRunThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_threshold_store() -> CellRunThresholdStore:
    return MemoryCellRunThresholdStore(items={}, order=[])


@dataclass
class CachedCellRunThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunThresholdStore
    entries: dict[str, CellRunThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunThreshold]:
        return self.inner.list()


def new_cached_cell_run_threshold_store(
    inner: MemoryCellRunThresholdStore,
    ttl: int,
    clock: Clock,
) -> CellRunThresholdStore:
    return CachedCellRunThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunThresholdQuery:
    """Selects cell run thresholds. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunThreshold]) -> list[CellRunThreshold]:
        matched: list[CellRunThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_thresholds(store: CellRunThresholdStore, query: CellRunThresholdQuery) -> list[CellRunThreshold]:
    return query.apply(store.list())


class CellRunThresholdAdjuster(Protocol):
    """One step of the cell run threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunThreshold, value: float) -> float: ...


@dataclass
class TitleCellRunThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CellRunThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCellRunThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCellRunThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCellRunThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCellRunThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCellRunThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CellRunThresholdEngine:
    """Runs the cell run threshold steps in order and keeps a trace of each."""

    steps: list[CellRunThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunThreshold) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[CellRunThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_threshold_engine(flags: Registry) -> CellRunThresholdEngine:
    return CellRunThresholdEngine(
        steps=[TitleCellRunThresholdAdjuster(factors={"retail": 1.31}), TieredCellRunThresholdAdjuster(bounds=[1197.0, 2937.0], rates=[0.82, 1.1]), MinimumCellRunThresholdAdjuster(minimum=27.8), CapCellRunThresholdAdjuster(cap=17469.0), RoundingCellRunThresholdAdjuster(step=0.25), FlaggedCellRunThresholdAdjuster(flags=flags, flag="cell-run-threshold-pending", percent=-2.9)],
        trace=[],
        floor=3.2,
        ceiling=62049.4,
    )


@dataclass
class CellRunThresholdView:
    """How screens and exports show a cell run threshold."""

    code: str
    title: str
    floor_value: str
    sequence: str
    quantity_text: str
    status_label: str


def to_cell_run_threshold_view(item: CellRunThreshold) -> CellRunThresholdView:
    return CellRunThresholdView(
        code=item.code,
        title=item.title,
        floor_value=format(item.floor_value, ".2f"),
        sequence=str(item.sequence),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_threshold_views(items: list[CellRunThreshold]) -> list[CellRunThresholdView]:
    views: list[CellRunThresholdView] = []
    for item in items:
        views.append(to_cell_run_threshold_view(item))
    return views


def sum_cell_run_threshold_view(view: CellRunThresholdView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_sequence = int(view.sequence)
    parsed_quantity = int(view.quantity_text)
    return parsed_floor_value + float(parsed_sequence) + float(parsed_quantity)


@dataclass
class CellRunThresholdReport:
    """Totals of cell run thresholds by title."""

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


def build_cell_run_threshold_report(
    title: str,
    items: list[CellRunThreshold],
    clock: Clock,
) -> CellRunThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return CellRunThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_cell_run_threshold_code(code: str) -> str:
    """Puts a cell run threshold code in its canonical CRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRT-"):
        return clean
    return f"CRT-{clean.replace(' ', '-')}"


def merge_cell_run_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
