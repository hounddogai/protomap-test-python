"""Weighted metric claims: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedMetricClaimStatus(StrEnum):
    """Where a weighted metric claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedMetricClaim:
    """The record of a weighted metric claim and its current status."""

    code: str
    name: str
    attributes: dict[str, str]
    label: str
    batch_size: int
    feature_name: str
    source: str
    tags: list[str]
    description: str
    row_count: int
    window_days: int
    status: WeightedMetricClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedMetricClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedMetricClaimStatus) -> bool:
        match self.status:
            case WeightedMetricClaimStatus.PLANNED:
                return next_ == WeightedMetricClaimStatus.CANCELLED
            case WeightedMetricClaimStatus.SCHEDULED:
                return next_ == WeightedMetricClaimStatus.COMPLETED or next_ == WeightedMetricClaimStatus.CANCELLED
            case WeightedMetricClaimStatus.IN_PROGRESS:
                match next_:
                    case WeightedMetricClaimStatus.COMPLETED | WeightedMetricClaimStatus.CANCELLED:
                        return True
                return False
            case WeightedMetricClaimStatus.COMPLETED:
                return next_ == WeightedMetricClaimStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedMetricClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted metric claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted metric claim'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.batch_size) - float(self.row_count), 2)

    def copy(self) -> WeightedMetricClaim:
        return WeightedMetricClaim(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            label=self.label,
            batch_size=self.batch_size,
            feature_name=self.feature_name,
            source=self.source,
            tags=self.tags,
            description=self.description,
            row_count=self.row_count,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_metric_claim(code: str, name: str) -> WeightedMetricClaim:
    """Starts a weighted metric claim in status planned."""
    return WeightedMetricClaim(
        code=code,
        name=name,
        attributes={},
        label="",
        batch_size=0,
        feature_name="",
        source="",
        tags=[],
        description="",
        row_count=0,
        window_days=0,
        status=WeightedMetricClaimStatus.PLANNED,
    )


class WeightedMetricClaimRule(Protocol):
    """A rule a weighted metric claim must pass. Check returns its problems, or none."""

    def check(self, item: WeightedMetricClaim) -> list[str]: ...


@dataclass
class WeightedMetricClaimWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedMetricClaim) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedMetricClaimLabelLengthRule:
    max_length: int

    def check(self, item: WeightedMetricClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMetricClaimCodeLengthRule:
    max_length: int

    def check(self, item: WeightedMetricClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMetricClaimValidator:
    """Runs every rule of a weighted metric claim."""

    rules: list[WeightedMetricClaimRule]

    def validate(self, item: WeightedMetricClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedMetricClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedMetricClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_metric_claim_validator() -> WeightedMetricClaimValidator:
    return WeightedMetricClaimValidator(
        rules=[WeightedMetricClaimWindowDaysRangeRule(min=64, max=80), WeightedMetricClaimLabelLengthRule(max_length=32), WeightedMetricClaimCodeLengthRule(max_length=86400)],
    )


class WeightedMetricClaimStore(Protocol):
    """Keeps weighted metric claims by code."""

    def find(self, code: str) -> WeightedMetricClaim | None: ...

    def save(self, item: WeightedMetricClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedMetricClaim]: ...


@dataclass
class MemoryWeightedMetricClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedMetricClaim]
    order: list[str]

    def find(self, code: str) -> WeightedMetricClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedMetricClaim) -> None:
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

    def list(self) -> list[WeightedMetricClaim]:
        out: list[WeightedMetricClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_metric_claim_store() -> WeightedMetricClaimStore:
    return MemoryWeightedMetricClaimStore(items={}, order=[])


@dataclass
class CachedWeightedMetricClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedMetricClaimStore
    entries: dict[str, WeightedMetricClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedMetricClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedMetricClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedMetricClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedMetricClaim]:
        return self.inner.list()


def new_cached_weighted_metric_claim_store(
    inner: MemoryWeightedMetricClaimStore,
    ttl: int,
    clock: Clock,
) -> WeightedMetricClaimStore:
    return CachedWeightedMetricClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedMetricClaimQuery:
    """Selects weighted metric claims. Empty fields match all."""

    source: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedMetricClaim) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedMetricClaim]) -> list[WeightedMetricClaim]:
        matched: list[WeightedMetricClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_metric_claims(
    store: WeightedMetricClaimStore,
    query: WeightedMetricClaimQuery,
) -> list[WeightedMetricClaim]:
    return query.apply(store.list())


class WeightedMetricClaimStep(Protocol):
    """One step of the weighted metric claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedMetricClaim, value: float) -> float: ...


@dataclass
class RoundingWeightedMetricClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedMetricClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumWeightedMetricClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedMetricClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceWeightedMetricClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: WeightedMetricClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedMetricClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedMetricClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedMetricClaimEngine:
    """Runs the weighted metric claim steps in order and keeps a trace of each."""

    steps: list[WeightedMetricClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedMetricClaim) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedMetricClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_metric_claim_engine() -> WeightedMetricClaimEngine:
    return WeightedMetricClaimEngine(
        steps=[RoundingWeightedMetricClaimAdjuster(step=5.0), MinimumWeightedMetricClaimAdjuster(minimum=3.7), SourceWeightedMetricClaimAdjuster(factors={"east": 1.14, "online": 0.86, "west": 0.93}), CapWeightedMetricClaimAdjuster(cap=21893.0)],
        trace=[],
        floor=3.5,
        ceiling=63424.1,
    )


@dataclass
class WeightedMetricClaimView:
    """How screens and exports show a weighted metric claim."""

    code: str
    name: str
    label: str
    batch_size: str
    feature_name: str
    source: str
    description: str
    row_count: str
    window_days_text: str
    status_label: str


def to_weighted_metric_claim_view(item: WeightedMetricClaim) -> WeightedMetricClaimView:
    return WeightedMetricClaimView(
        code=truncate(item.code, 120),
        name=item.name,
        label=item.label,
        batch_size=str(item.batch_size),
        feature_name=truncate(item.feature_name, 80),
        source=truncate(item.source, 80),
        description=item.description,
        row_count=str(item.row_count),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_metric_claim_views(items: list[WeightedMetricClaim]) -> list[WeightedMetricClaimView]:
    views: list[WeightedMetricClaimView] = []
    for item in items:
        views.append(to_weighted_metric_claim_view(item))
    return views


def sum_weighted_metric_claim_view(view: WeightedMetricClaimView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_row_count = int(view.row_count)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_batch_size) + float(parsed_row_count) + float(parsed_window_days)


@dataclass
class WeightedMetricClaimReport:
    """Totals of weighted metric claims by source."""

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


def build_weighted_metric_claim_report(
    title: str,
    items: list[WeightedMetricClaim],
    clock: Clock,
) -> WeightedMetricClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return WeightedMetricClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedMetricClaimManager:
    """Moves weighted metric claims through their life cycle and keeps a journal of what it did."""

    store: WeightedMetricClaimStore
    validator: WeightedMetricClaimValidator
    clock: Clock
    journal: list[str]
    engine: WeightedMetricClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted metric claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedMetricClaimStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted metric claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedMetricClaimStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted metric claim {code} not found")
        result = self.engine.evaluate(item)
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


def new_weighted_metric_claim_manager(store: WeightedMetricClaimStore, clock: Clock) -> WeightedMetricClaimManager:
    return WeightedMetricClaimManager(
        store=store,
        validator=default_weighted_metric_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_metric_claim_engine(),
    )


def classify_weighted_metric_claim(score: float) -> str:
    """Names the band a weighted metric claim score falls in."""
    if score < 33.1:
        return "minimal"
    if score < 54.8:
        return "watch"
    if score < 67.9:
        return "ok"
    return "elevated"


def weighted_metric_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_weighted_metric_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
