"""Weighted notebook overrides: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class WeightedNotebookOverrideStatus(StrEnum):
    """Where a weighted notebook override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedNotebookOverride:
    """A weighted notebook override. Its code is unique within a tenant."""

    code: str
    label: str
    attributes: dict[str, str]
    partition: str
    checksum: str
    external_ref: str
    model_id: str
    null_ratio: float
    attempts: int
    column: str
    status: WeightedNotebookOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedNotebookOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedNotebookOverrideStatus) -> bool:
        match self.status:
            case WeightedNotebookOverrideStatus.PLANNED:
                return next_ == WeightedNotebookOverrideStatus.COMPLETED or next_ == WeightedNotebookOverrideStatus.CANCELLED
            case WeightedNotebookOverrideStatus.SCHEDULED:
                return next_ == WeightedNotebookOverrideStatus.CANCELLED
            case WeightedNotebookOverrideStatus.IN_PROGRESS:
                return next_ == WeightedNotebookOverrideStatus.COMPLETED
            case WeightedNotebookOverrideStatus.COMPLETED:
                match next_:
                    case WeightedNotebookOverrideStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedNotebookOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted notebook override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.attempts) * self.null_ratio, 2)

    def copy(self) -> WeightedNotebookOverride:
        return WeightedNotebookOverride(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            partition=self.partition,
            checksum=self.checksum,
            external_ref=self.external_ref,
            model_id=self.model_id,
            null_ratio=self.null_ratio,
            attempts=self.attempts,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_notebook_override(code: str, label: str) -> WeightedNotebookOverride:
    """Starts a weighted notebook override in status planned."""
    return WeightedNotebookOverride(
        code=code,
        label=label,
        attributes={},
        partition="",
        checksum="",
        external_ref="",
        model_id="",
        null_ratio=0.0,
        attempts=0,
        column="",
        status=WeightedNotebookOverrideStatus.PLANNED,
    )


class WeightedNotebookOverrideRule(Protocol):
    """A rule a weighted notebook override must pass. Check returns its problems, or none."""

    def check(self, item: WeightedNotebookOverride) -> list[str]: ...


@dataclass
class WeightedNotebookOverrideChecksumLengthRule:
    max_length: int

    def check(self, item: WeightedNotebookOverride) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedNotebookOverrideLabelLengthRule:
    max_length: int

    def check(self, item: WeightedNotebookOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedNotebookOverrideRequiredPartitionRule:
    message: str

    def check(self, item: WeightedNotebookOverride) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedNotebookOverrideAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: WeightedNotebookOverride) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class WeightedNotebookOverrideAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: WeightedNotebookOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is duplicated"]
        return []


@dataclass
class WeightedNotebookOverrideValidator:
    """Runs every rule of a weighted notebook override."""

    rules: list[WeightedNotebookOverrideRule]

    def validate(self, item: WeightedNotebookOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedNotebookOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedNotebookOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_notebook_override_validator() -> WeightedNotebookOverrideValidator:
    return WeightedNotebookOverrideValidator(
        rules=[WeightedNotebookOverrideChecksumLengthRule(max_length=3600), WeightedNotebookOverrideLabelLengthRule(max_length=80), WeightedNotebookOverrideRequiredPartitionRule(message="weighted notebook override needs an entry"), WeightedNotebookOverrideAttemptsRangeRule(min=32, max=255), WeightedNotebookOverrideAllowedPartitionRule(allowed=["tiered"])],
    )


class WeightedNotebookOverrideStore(Protocol):
    """Keeps weighted notebook overrides by code."""

    def find(self, code: str) -> WeightedNotebookOverride | None: ...

    def save(self, item: WeightedNotebookOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedNotebookOverride]: ...


@dataclass
class MemoryWeightedNotebookOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedNotebookOverride]
    order: list[str]

    def find(self, code: str) -> WeightedNotebookOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedNotebookOverride) -> None:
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

    def list(self) -> list[WeightedNotebookOverride]:
        out: list[WeightedNotebookOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_notebook_override_store() -> WeightedNotebookOverrideStore:
    return MemoryWeightedNotebookOverrideStore(items={}, order=[])


@dataclass
class CachedWeightedNotebookOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedNotebookOverrideStore
    entries: dict[str, WeightedNotebookOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedNotebookOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedNotebookOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedNotebookOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedNotebookOverride]:
        return self.inner.list()


def new_cached_weighted_notebook_override_store(
    inner: MemoryWeightedNotebookOverrideStore,
    ttl: int,
    clock: Clock,
) -> WeightedNotebookOverrideStore:
    return CachedWeightedNotebookOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedNotebookOverrideQuery:
    """Selects weighted notebook overrides. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedNotebookOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedNotebookOverride]) -> list[WeightedNotebookOverride]:
        matched: list[WeightedNotebookOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_notebook_overrides(
    store: WeightedNotebookOverrideStore,
    query: WeightedNotebookOverrideQuery,
) -> list[WeightedNotebookOverride]:
    return query.apply(store.list())


class WeightedNotebookOverrideAdjuster(Protocol):
    """One step of the weighted notebook override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedNotebookOverride, value: float) -> float: ...


@dataclass
class MinimumWeightedNotebookOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedNotebookOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedNotebookOverrideAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: WeightedNotebookOverride, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class CapWeightedNotebookOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedNotebookOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingWeightedNotebookOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedNotebookOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedNotebookOverrideEngine:
    """Runs the weighted notebook override steps in order and keeps a trace of each."""

    steps: list[WeightedNotebookOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedNotebookOverride) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedNotebookOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_notebook_override_engine() -> WeightedNotebookOverrideEngine:
    return WeightedNotebookOverrideEngine(
        steps=[MinimumWeightedNotebookOverrideAdjuster(minimum=24.7), WeightedNotebookOverrideAttemptsOffsetAdjuster(weight=0.42), CapWeightedNotebookOverrideAdjuster(cap=3264.0), RoundingWeightedNotebookOverrideAdjuster(step=0.25)],
        trace=[],
        floor=0.7,
        ceiling=94338.3,
    )


@dataclass
class WeightedNotebookOverrideView:
    """How screens and exports show a weighted notebook override."""

    code: str
    label: str
    partition_text: str
    checksum: str
    external_ref_text: str
    model_id: str
    null_ratio: str
    attempts: str
    column_text: str
    status_label: str


def to_weighted_notebook_override_view(item: WeightedNotebookOverride) -> WeightedNotebookOverrideView:
    return WeightedNotebookOverrideView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 64),
        partition_text=item.partition,
        checksum=item.checksum,
        external_ref_text=item.external_ref,
        model_id=item.model_id,
        null_ratio=format(item.null_ratio, ".2f"),
        attempts=str(item.attempts),
        column_text=truncate(item.column, 40),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_notebook_override_views(
    items: list[WeightedNotebookOverride],
) -> list[WeightedNotebookOverrideView]:
    views: list[WeightedNotebookOverrideView] = []
    for item in items:
        views.append(to_weighted_notebook_override_view(item))
    return views


def sum_weighted_notebook_override_view(view: WeightedNotebookOverrideView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_attempts = int(view.attempts)
    return parsed_null_ratio + float(parsed_attempts)


def merge_weighted_notebook_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_notebook_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def weighted_notebook_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18977.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18977.0:
            break
        spent += amount
        accepted += 1
    return accepted
