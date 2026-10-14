"""Default training run bundles: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultTrainingRunBundleStatus(StrEnum):
    """Where a default training run bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultTrainingRunBundle:
    """The record of a default training run bundle and its current status."""

    code: str
    name: str
    threshold: float
    null_ratio: float
    category: str
    margin: float
    status: DefaultTrainingRunBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTrainingRunBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultTrainingRunBundleStatus) -> bool:
        match self.status:
            case DefaultTrainingRunBundleStatus.PLANNED:
                match next_:
                    case DefaultTrainingRunBundleStatus.COMPLETED | DefaultTrainingRunBundleStatus.CANCELLED:
                        return True
                return False
            case DefaultTrainingRunBundleStatus.SCHEDULED:
                match next_:
                    case DefaultTrainingRunBundleStatus.CANCELLED:
                        return True
                return False
            case DefaultTrainingRunBundleStatus.IN_PROGRESS:
                return next_ == DefaultTrainingRunBundleStatus.COMPLETED or next_ == DefaultTrainingRunBundleStatus.CANCELLED
            case DefaultTrainingRunBundleStatus.COMPLETED:
                match next_:
                    case DefaultTrainingRunBundleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultTrainingRunBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default training run bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(self.null_ratio * self.threshold, 2)

    def copy(self) -> DefaultTrainingRunBundle:
        return DefaultTrainingRunBundle(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            null_ratio=self.null_ratio,
            category=self.category,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_training_run_bundle(code: str, name: str) -> DefaultTrainingRunBundle:
    """Starts a default training run bundle in status planned."""
    return DefaultTrainingRunBundle(
        code=code,
        name=name,
        threshold=0.0,
        null_ratio=0.0,
        category="",
        margin=0.0,
        status=DefaultTrainingRunBundleStatus.PLANNED,
    )


class DefaultTrainingRunBundleRule(Protocol):
    """A rule a default training run bundle must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTrainingRunBundle) -> list[str]: ...


@dataclass
class DefaultTrainingRunBundleCodePrefixRule:
    prefix: str

    def check(self, item: DefaultTrainingRunBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultTrainingRunBundleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DefaultTrainingRunBundle) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class DefaultTrainingRunBundleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultTrainingRunBundle) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultTrainingRunBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultTrainingRunBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class DefaultTrainingRunBundleRequiredCategoryRule:
    message: str

    def check(self, item: DefaultTrainingRunBundle) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTrainingRunBundleValidator:
    """Runs every rule of a default training run bundle."""

    rules: list[DefaultTrainingRunBundleRule]

    def validate(self, item: DefaultTrainingRunBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultTrainingRunBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTrainingRunBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_training_run_bundle_validator() -> DefaultTrainingRunBundleValidator:
    return DefaultTrainingRunBundleValidator(
        rules=[DefaultTrainingRunBundleCodePrefixRule(prefix="ACM"), DefaultTrainingRunBundleThresholdRangeRule(min=3.0, max=3043.0), DefaultTrainingRunBundleNullRatioRangeRule(min=3.5, max=3806.5), DefaultTrainingRunBundleAllowedCodeRule(allowed=["rolling", "weighted", "fallback"]), DefaultTrainingRunBundleRequiredCategoryRule(message="default training run bundle needs an entry")],
    )


class DefaultTrainingRunBundleStore(Protocol):
    """Keeps default training run bundles by code."""

    def find(self, code: str) -> DefaultTrainingRunBundle | None: ...

    def save(self, item: DefaultTrainingRunBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTrainingRunBundle]: ...


@dataclass
class MemoryDefaultTrainingRunBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTrainingRunBundle]
    order: list[str]

    def find(self, code: str) -> DefaultTrainingRunBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTrainingRunBundle) -> None:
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

    def list(self) -> list[DefaultTrainingRunBundle]:
        out: list[DefaultTrainingRunBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_training_run_bundle_store() -> DefaultTrainingRunBundleStore:
    return MemoryDefaultTrainingRunBundleStore(items={}, order=[])


@dataclass
class CachedDefaultTrainingRunBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTrainingRunBundleStore
    entries: dict[str, DefaultTrainingRunBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTrainingRunBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTrainingRunBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTrainingRunBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTrainingRunBundle]:
        return self.inner.list()


def new_cached_default_training_run_bundle_store(
    inner: MemoryDefaultTrainingRunBundleStore,
    ttl: int,
    clock: Clock,
) -> DefaultTrainingRunBundleStore:
    return CachedDefaultTrainingRunBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTrainingRunBundleQuery:
    """Selects default training run bundles. Empty fields match all."""

    category: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTrainingRunBundle) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTrainingRunBundle]) -> list[DefaultTrainingRunBundle]:
        matched: list[DefaultTrainingRunBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_training_run_bundles(
    store: DefaultTrainingRunBundleStore,
    query: DefaultTrainingRunBundleQuery,
) -> list[DefaultTrainingRunBundle]:
    return query.apply(store.list())


class DefaultTrainingRunBundleStep(Protocol):
    """One step of the default training run bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultTrainingRunBundle, value: float) -> float: ...


@dataclass
class RoundingDefaultTrainingRunBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultTrainingRunBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultTrainingRunBundleMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: DefaultTrainingRunBundle, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class CapDefaultTrainingRunBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultTrainingRunBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultTrainingRunBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultTrainingRunBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultTrainingRunBundleEngine:
    """Runs the default training run bundle steps in order and keeps a trace of each."""

    steps: list[DefaultTrainingRunBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultTrainingRunBundle) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[DefaultTrainingRunBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_training_run_bundle_engine() -> DefaultTrainingRunBundleEngine:
    return DefaultTrainingRunBundleEngine(
        steps=[RoundingDefaultTrainingRunBundleAdjuster(step=0.25), DefaultTrainingRunBundleMarginOffsetAdjuster(weight=1.96), CapDefaultTrainingRunBundleAdjuster(cap=13111.0), MinimumDefaultTrainingRunBundleAdjuster(minimum=2.5)],
        trace=[],
        floor=3.2,
        ceiling=49819.7,
    )


@dataclass
class DefaultTrainingRunBundleReport:
    """Totals of default training run bundles by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_default_training_run_bundle_report(
    title: str,
    items: list[DefaultTrainingRunBundle],
    clock: Clock,
) -> DefaultTrainingRunBundleReport:
    groups: dict[str, list[DefaultTrainingRunBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultTrainingRunBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return DefaultTrainingRunBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultTrainingRunBundleWorkflow:
    """Moves default training run bundles through their life cycle and keeps a journal of what it did."""

    store: DefaultTrainingRunBundleStore
    validator: DefaultTrainingRunBundleValidator
    clock: Clock
    journal: list[str]
    engine: DefaultTrainingRunBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default training run bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultTrainingRunBundleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default training run bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultTrainingRunBundleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default training run bundle {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_default_training_run_bundle_workflow(
    store: DefaultTrainingRunBundleStore,
    clock: Clock,
) -> DefaultTrainingRunBundleWorkflow:
    return DefaultTrainingRunBundleWorkflow(
        store=store,
        validator=default_default_training_run_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_default_training_run_bundle_engine(),
    )


def merge_default_training_run_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_training_run_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def default_training_run_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_training_run_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11987.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11987.0:
            break
        spent += amount
        accepted += 1
    return accepted
