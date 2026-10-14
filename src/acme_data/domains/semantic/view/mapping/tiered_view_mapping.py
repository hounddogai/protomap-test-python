"""Tiered view mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredViewMappingStatus(StrEnum):
    """Where a tiered view mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredViewMapping:
    """One tiered view mapping, with what the planners need to act on it."""

    code: str
    title: str
    weight: float
    budget: float
    accuracy: float
    dataset_id: str
    status: TieredViewMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredViewMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredViewMappingStatus) -> bool:
        match self.status:
            case TieredViewMappingStatus.CREATED:
                return next_ == TieredViewMappingStatus.VALIDATED or next_ == TieredViewMappingStatus.PUBLISHED
            case TieredViewMappingStatus.VALIDATED:
                return next_ == TieredViewMappingStatus.PUBLISHED
            case TieredViewMappingStatus.PUBLISHED:
                match next_:
                    case TieredViewMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredViewMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered view mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(self.budget - self.accuracy, 2)

    def copy(self) -> TieredViewMapping:
        return TieredViewMapping(
            code=self.code,
            title=self.title,
            weight=self.weight,
            budget=self.budget,
            accuracy=self.accuracy,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_view_mapping(code: str, title: str) -> TieredViewMapping:
    """Starts a tiered view mapping in status created."""
    return TieredViewMapping(
        code=code,
        title=title,
        weight=0.0,
        budget=0.0,
        accuracy=0.0,
        dataset_id="",
        status=TieredViewMappingStatus.CREATED,
    )


class TieredViewMappingRule(Protocol):
    """A rule a tiered view mapping must pass. Check returns its problems, or none."""

    def check(self, item: TieredViewMapping) -> list[str]: ...


@dataclass
class TieredViewMappingTitleLengthRule:
    max_length: int

    def check(self, item: TieredViewMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredViewMappingBudgetRangeRule:
    min: float
    max: float

    def check(self, item: TieredViewMapping) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredViewMappingDatasetIdLengthRule:
    max_length: int

    def check(self, item: TieredViewMapping) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredViewMappingCodeLengthRule:
    max_length: int

    def check(self, item: TieredViewMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredViewMappingRequiredTitleRule:
    message: str

    def check(self, item: TieredViewMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredViewMappingValidator:
    """Runs every rule of a tiered view mapping."""

    rules: list[TieredViewMappingRule]

    def validate(self, item: TieredViewMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredViewMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredViewMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_view_mapping_validator() -> TieredViewMappingValidator:
    return TieredViewMappingValidator(
        rules=[TieredViewMappingTitleLengthRule(max_length=64), TieredViewMappingBudgetRangeRule(min=8.2, max=901.1), TieredViewMappingDatasetIdLengthRule(max_length=1000), TieredViewMappingCodeLengthRule(max_length=120), TieredViewMappingRequiredTitleRule(message="tiered view mapping needs an entry")],
    )


class TieredViewMappingStore(Protocol):
    """Keeps tiered view mappings by code."""

    def find(self, code: str) -> TieredViewMapping | None: ...

    def save(self, item: TieredViewMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredViewMapping]: ...


@dataclass
class MemoryTieredViewMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredViewMapping]
    order: list[str]

    def find(self, code: str) -> TieredViewMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredViewMapping) -> None:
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

    def list(self) -> list[TieredViewMapping]:
        out: list[TieredViewMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_view_mapping_store() -> TieredViewMappingStore:
    return MemoryTieredViewMappingStore(items={}, order=[])


@dataclass
class CachedTieredViewMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredViewMappingStore
    entries: dict[str, TieredViewMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredViewMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredViewMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredViewMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredViewMapping]:
        return self.inner.list()


def new_cached_tiered_view_mapping_store(
    inner: MemoryTieredViewMappingStore,
    ttl: int,
    clock: Clock,
) -> TieredViewMappingStore:
    return CachedTieredViewMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredViewMappingQuery:
    """Selects tiered view mappings. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredViewMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredViewMapping]) -> list[TieredViewMapping]:
        matched: list[TieredViewMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_view_mappings(
    store: TieredViewMappingStore,
    query: TieredViewMappingQuery,
) -> list[TieredViewMapping]:
    return query.apply(store.list())


class TieredViewMappingStep(Protocol):
    """One step of the tiered view mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredViewMapping, value: float) -> float: ...


@dataclass
class MinimumTieredViewMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredViewMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTieredViewMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredViewMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedTieredViewMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredViewMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredViewMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredViewMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredViewMappingEngine:
    """Runs the tiered view mapping steps in order and keeps a trace of each."""

    steps: list[TieredViewMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredViewMapping) -> float:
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

    def evaluate_all(self, items: list[TieredViewMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_view_mapping_engine(flags: Registry) -> TieredViewMappingEngine:
    return TieredViewMappingEngine(
        steps=[MinimumTieredViewMappingAdjuster(minimum=22.9), TieredTieredViewMappingAdjuster(bounds=[4729.0, 5722.0], rates=[1.18, 1.2]), FlaggedTieredViewMappingAdjuster(flags=flags, flag="tiered-view-mapping-batched", percent=3.8), RoundingTieredViewMappingAdjuster(step=5.0)],
        trace=[],
        floor=0.1,
        ceiling=15206.7,
    )


@dataclass
class TieredViewMappingView:
    """How screens and exports show a tiered view mapping."""

    code: str
    title_text: str
    weight: str
    budget: str
    accuracy: str
    dataset_id: str
    status_label: str


def to_tiered_view_mapping_view(item: TieredViewMapping) -> TieredViewMappingView:
    return TieredViewMappingView(
        code=item.code,
        title_text=item.title,
        weight=format(item.weight, ".2f"),
        budget=format(item.budget, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        dataset_id=truncate(item.dataset_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_view_mapping_views(items: list[TieredViewMapping]) -> list[TieredViewMappingView]:
    views: list[TieredViewMappingView] = []
    for item in items:
        views.append(to_tiered_view_mapping_view(item))
    return views


def sum_tiered_view_mapping_view(view: TieredViewMappingView) -> float:
    parsed_weight = float(view.weight)
    parsed_budget = float(view.budget)
    parsed_accuracy = float(view.accuracy)
    return parsed_weight + parsed_budget + parsed_accuracy


@dataclass
class TieredViewMappingReport:
    """Totals of tiered view mappings by title."""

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


def build_tiered_view_mapping_report(
    title: str,
    items: list[TieredViewMapping],
    clock: Clock,
) -> TieredViewMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredViewMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredViewMappingDesk:
    """Moves tiered view mappings through their life cycle and keeps a journal of what it did."""

    store: TieredViewMappingStore
    validator: TieredViewMappingValidator
    clock: Clock
    journal: list[str]
    engine: TieredViewMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered view mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredViewMappingStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered view mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredViewMappingStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered view mapping {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_tiered_view_mapping_desk(
    store: TieredViewMappingStore,
    clock: Clock,
    flags: Registry,
) -> TieredViewMappingDesk:
    return TieredViewMappingDesk(
        store=store,
        validator=default_tiered_view_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_view_mapping_engine(flags),
    )


def normalize_tiered_view_mapping_code(code: str) -> str:
    """Puts a tiered view mapping code in its canonical TVM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TVM-"):
        return clean
    return f"TVM-{clean.replace(' ', '-')}"


def merge_tiered_view_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_view_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
