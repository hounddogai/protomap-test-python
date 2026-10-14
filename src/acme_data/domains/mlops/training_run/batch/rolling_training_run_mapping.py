"""Rolling training run mappings: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingTrainingRunMappingStatus(StrEnum):
    """Where a rolling training run mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingTrainingRunMapping:
    """A rolling training run mapping. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    visible: bool
    freshness_hours: int
    created_at: int
    duration_minutes: int
    status: RollingTrainingRunMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTrainingRunMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingTrainingRunMappingStatus) -> bool:
        match self.status:
            case RollingTrainingRunMappingStatus.DRAFT:
                match next_:
                    case RollingTrainingRunMappingStatus.CLOSED:
                        return True
                return False
            case RollingTrainingRunMappingStatus.PENDING:
                match next_:
                    case RollingTrainingRunMappingStatus.CLOSED:
                        return True
                return False
            case RollingTrainingRunMappingStatus.ACTIVE:
                match next_:
                    case RollingTrainingRunMappingStatus.SUSPENDED:
                        return True
                return False
            case RollingTrainingRunMappingStatus.SUSPENDED:
                return next_ == RollingTrainingRunMappingStatus.CLOSED
        return False

    def move_to(self, next_: RollingTrainingRunMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling training run mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_total(self) -> float:
        return round(float(self.created_at) + float(self.duration_minutes), 2)

    def copy(self) -> RollingTrainingRunMapping:
        return RollingTrainingRunMapping(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            visible=self.visible,
            freshness_hours=self.freshness_hours,
            created_at=self.created_at,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_training_run_mapping(code: str, title: str) -> RollingTrainingRunMapping:
    """Starts a rolling training run mapping in status draft."""
    return RollingTrainingRunMapping(
        code=code,
        title=title,
        job_id="",
        visible=False,
        freshness_hours=0,
        created_at=0,
        duration_minutes=0,
        status=RollingTrainingRunMappingStatus.DRAFT,
    )


class RollingTrainingRunMappingRule(Protocol):
    """A rule a rolling training run mapping must pass. Check returns its problems, or none."""

    def check(self, item: RollingTrainingRunMapping) -> list[str]: ...


@dataclass
class RollingTrainingRunMappingVisibleGuardRule:
    limit: int

    def check(self, item: RollingTrainingRunMapping) -> list[str]:
        if item.visible and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while visible"]
        return []


@dataclass
class RollingTrainingRunMappingJobIdLengthRule:
    max_length: int

    def check(self, item: RollingTrainingRunMapping) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTrainingRunMappingAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: RollingTrainingRunMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is missing"]
        return []


@dataclass
class RollingTrainingRunMappingRequiredJobIdRule:
    message: str

    def check(self, item: RollingTrainingRunMapping) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTrainingRunMappingRequiredTitleRule:
    message: str

    def check(self, item: RollingTrainingRunMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTrainingRunMappingValidator:
    """Runs every rule of a rolling training run mapping."""

    rules: list[RollingTrainingRunMappingRule]

    def validate(self, item: RollingTrainingRunMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingTrainingRunMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingTrainingRunMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_training_run_mapping_validator() -> RollingTrainingRunMappingValidator:
    return RollingTrainingRunMappingValidator(
        rules=[RollingTrainingRunMappingVisibleGuardRule(limit=86400), RollingTrainingRunMappingJobIdLengthRule(max_length=64), RollingTrainingRunMappingAllowedJobIdRule(allowed=["legacy", "lenient", "batched"]), RollingTrainingRunMappingRequiredJobIdRule(message="rolling training run mapping needs a value"), RollingTrainingRunMappingRequiredTitleRule(message="rolling training run mapping needs an entry")],
    )


class RollingTrainingRunMappingStore(Protocol):
    """Keeps rolling training run mappings by code."""

    def find(self, code: str) -> RollingTrainingRunMapping | None: ...

    def save(self, item: RollingTrainingRunMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingTrainingRunMapping]: ...


@dataclass
class MemoryRollingTrainingRunMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingTrainingRunMapping]
    order: list[str]

    def find(self, code: str) -> RollingTrainingRunMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingTrainingRunMapping) -> None:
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

    def list(self) -> list[RollingTrainingRunMapping]:
        out: list[RollingTrainingRunMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_training_run_mapping_store() -> RollingTrainingRunMappingStore:
    return MemoryRollingTrainingRunMappingStore(items={}, order=[])


@dataclass
class CachedRollingTrainingRunMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingTrainingRunMappingStore
    entries: dict[str, RollingTrainingRunMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingTrainingRunMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingTrainingRunMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingTrainingRunMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingTrainingRunMapping]:
        return self.inner.list()


def new_cached_rolling_training_run_mapping_store(
    inner: MemoryRollingTrainingRunMappingStore,
    ttl: int,
    clock: Clock,
) -> RollingTrainingRunMappingStore:
    return CachedRollingTrainingRunMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingTrainingRunMappingQuery:
    """Selects rolling training run mappings. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingTrainingRunMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingTrainingRunMapping]) -> list[RollingTrainingRunMapping]:
        matched: list[RollingTrainingRunMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_training_run_mappings(
    store: RollingTrainingRunMappingStore,
    query: RollingTrainingRunMappingQuery,
) -> list[RollingTrainingRunMapping]:
    return query.apply(store.list())


class RollingTrainingRunMappingFactor(Protocol):
    """One step of the rolling training run mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingTrainingRunMapping, value: float) -> float: ...


@dataclass
class RoundingRollingTrainingRunMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingTrainingRunMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRollingTrainingRunMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingTrainingRunMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRollingTrainingRunMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingTrainingRunMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingTrainingRunMappingEngine:
    """Runs the rolling training run mapping steps in order and keeps a trace of each."""

    steps: list[RollingTrainingRunMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingTrainingRunMapping) -> float:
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

    def evaluate_all(self, items: list[RollingTrainingRunMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_training_run_mapping_engine() -> RollingTrainingRunMappingEngine:
    return RollingTrainingRunMappingEngine(
        steps=[RoundingRollingTrainingRunMappingAdjuster(step=0.5), MinimumRollingTrainingRunMappingAdjuster(minimum=16.9), TieredRollingTrainingRunMappingAdjuster(bounds=[3231.0, 4318.0, 4481.0, 8268.0], rates=[0.92, 0.88, 0.84, 1.04])],
        trace=[],
        floor=2.3,
        ceiling=71182.1,
    )


@dataclass
class RollingTrainingRunMappingReport:
    """Totals of rolling training run mappings by title."""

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


def build_rolling_training_run_mapping_report(
    title: str,
    items: list[RollingTrainingRunMapping],
    clock: Clock,
) -> RollingTrainingRunMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingTrainingRunMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_training_run_mapping_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_rolling_training_run_mapping_code(code: str) -> str:
    """Puts a rolling training run mapping code in its canonical RTRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTRM-"):
        return clean
    return f"RTRM-{clean.replace(' ', '-')}"


def merge_rolling_training_run_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
