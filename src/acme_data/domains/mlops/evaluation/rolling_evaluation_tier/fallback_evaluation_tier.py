"""Fallback evaluation tiers: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.targets.scheduled_shadow_target import ScheduledShadowTarget
from acme_data.domains.mlops.shadow.targets.weighted_shadow_milestone import weighted_shadow_milestone_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackEvaluationTierStatus(StrEnum):
    """Where a fallback evaluation tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackEvaluationTier:
    """A fallback evaluation tier. Its code is unique within a tenant."""

    code: str
    name: str
    maximum: float
    label: str
    checksum: str
    source: str
    partition: str
    ratio: float
    sequence: int
    amount: float
    status: FallbackEvaluationTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackEvaluationTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackEvaluationTierStatus) -> bool:
        match self.status:
            case FallbackEvaluationTierStatus.PLANNED:
                match next_:
                    case FallbackEvaluationTierStatus.CANCELLED:
                        return True
                return False
            case FallbackEvaluationTierStatus.SCHEDULED:
                return next_ == FallbackEvaluationTierStatus.COMPLETED or next_ == FallbackEvaluationTierStatus.CANCELLED
            case FallbackEvaluationTierStatus.IN_PROGRESS:
                match next_:
                    case FallbackEvaluationTierStatus.COMPLETED | FallbackEvaluationTierStatus.CANCELLED:
                        return True
                return False
            case FallbackEvaluationTierStatus.COMPLETED:
                match next_:
                    case FallbackEvaluationTierStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackEvaluationTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback evaluation tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(self.maximum * self.amount, 2)

    def copy(self) -> FallbackEvaluationTier:
        return FallbackEvaluationTier(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            label=self.label,
            checksum=self.checksum,
            source=self.source,
            partition=self.partition,
            ratio=self.ratio,
            sequence=self.sequence,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_evaluation_tier(code: str, name: str) -> FallbackEvaluationTier:
    """Starts a fallback evaluation tier in status planned."""
    return FallbackEvaluationTier(
        code=code,
        name=name,
        maximum=0.0,
        label="",
        checksum="",
        source="",
        partition="",
        ratio=0.0,
        sequence=0,
        amount=0.0,
        status=FallbackEvaluationTierStatus.PLANNED,
    )


class FallbackEvaluationTierRule(Protocol):
    """A rule a fallback evaluation tier must pass. Check returns its problems, or none."""

    def check(self, item: FallbackEvaluationTier) -> list[str]: ...


@dataclass
class FallbackEvaluationTierMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FallbackEvaluationTier) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class FallbackEvaluationTierSequenceRangeRule:
    min: int
    max: int

    def check(self, item: FallbackEvaluationTier) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class FallbackEvaluationTierCodePrefixRule:
    prefix: str

    def check(self, item: FallbackEvaluationTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackEvaluationTierRequiredCodeRule:
    message: str

    def check(self, item: FallbackEvaluationTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackEvaluationTierValidator:
    """Runs every rule of a fallback evaluation tier."""

    rules: list[FallbackEvaluationTierRule]

    def validate(self, item: FallbackEvaluationTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackEvaluationTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackEvaluationTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_evaluation_tier_validator() -> FallbackEvaluationTierValidator:
    return FallbackEvaluationTierValidator(
        rules=[FallbackEvaluationTierMaximumRangeRule(min=4.3, max=2559.0), FallbackEvaluationTierSequenceRangeRule(min=80, max=255), FallbackEvaluationTierCodePrefixRule(prefix="ACM"), FallbackEvaluationTierRequiredCodeRule(message="fallback evaluation tier needs this field")],
    )


class FallbackEvaluationTierStore(Protocol):
    """Keeps fallback evaluation tiers by code."""

    def find(self, code: str) -> FallbackEvaluationTier | None: ...

    def save(self, item: FallbackEvaluationTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackEvaluationTier]: ...


@dataclass
class MemoryFallbackEvaluationTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackEvaluationTier]
    order: list[str]

    def find(self, code: str) -> FallbackEvaluationTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackEvaluationTier) -> None:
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

    def list(self) -> list[FallbackEvaluationTier]:
        out: list[FallbackEvaluationTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_evaluation_tier_store() -> FallbackEvaluationTierStore:
    return MemoryFallbackEvaluationTierStore(items={}, order=[])


@dataclass
class CachedFallbackEvaluationTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackEvaluationTierStore
    entries: dict[str, FallbackEvaluationTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackEvaluationTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackEvaluationTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackEvaluationTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackEvaluationTier]:
        return self.inner.list()


def new_cached_fallback_evaluation_tier_store(
    inner: MemoryFallbackEvaluationTierStore,
    ttl: int,
    clock: Clock,
) -> FallbackEvaluationTierStore:
    return CachedFallbackEvaluationTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackEvaluationTierQuery:
    """Selects fallback evaluation tiers. Empty fields match all."""

    source: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackEvaluationTier) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackEvaluationTier]) -> list[FallbackEvaluationTier]:
        matched: list[FallbackEvaluationTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_evaluation_tiers(
    store: FallbackEvaluationTierStore,
    query: FallbackEvaluationTierQuery,
) -> list[FallbackEvaluationTier]:
    return query.apply(store.list())


class FallbackEvaluationTierModifier(Protocol):
    """One step of the fallback evaluation tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackEvaluationTier, value: float) -> float: ...


@dataclass
class RoundingFallbackEvaluationTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackEvaluationTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFallbackEvaluationTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackEvaluationTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFallbackEvaluationTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackEvaluationTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackEvaluationTierSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: FallbackEvaluationTier, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class FallbackEvaluationTierEngine:
    """Runs the fallback evaluation tier steps in order and keeps a trace of each."""

    steps: list[FallbackEvaluationTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackEvaluationTier) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[FallbackEvaluationTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_evaluation_tier_engine() -> FallbackEvaluationTierEngine:
    return FallbackEvaluationTierEngine(
        steps=[RoundingFallbackEvaluationTierAdjuster(step=5.0), MinimumFallbackEvaluationTierAdjuster(minimum=4.9), CapFallbackEvaluationTierAdjuster(cap=5437.0), FallbackEvaluationTierSequenceOffsetAdjuster(weight=1.87)],
        trace=[],
        floor=4.1,
        ceiling=71904.1,
    )


@dataclass
class FallbackEvaluationTierReport:
    """Totals of fallback evaluation tiers by source."""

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


def build_fallback_evaluation_tier_report(
    title: str,
    items: list[FallbackEvaluationTier],
    clock: Clock,
) -> FallbackEvaluationTierReport:
    groups: dict[str, list[FallbackEvaluationTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackEvaluationTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return FallbackEvaluationTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackEvaluationTierService:
    """Moves fallback evaluation tiers through their life cycle and keeps a journal of what it did."""

    store: FallbackEvaluationTierStore
    validator: FallbackEvaluationTierValidator
    clock: Clock
    journal: list[str]
    engine: FallbackEvaluationTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackEvaluationTierStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackEvaluationTierStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation tier {code} not found")
        result = self.engine.run(item)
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


def new_fallback_evaluation_tier_service(
    store: FallbackEvaluationTierStore,
    clock: Clock,
) -> FallbackEvaluationTierService:
    return FallbackEvaluationTierService(
        store=store,
        validator=default_fallback_evaluation_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_evaluation_tier_engine(),
    )


def fallback_evaluation_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_fallback_evaluation_tier_code(code: str) -> str:
    """Puts a fallback evaluation tier code in its canonical FET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FET-"):
        return clean
    return f"FET-{clean.replace(' ', '-')}"


def summarize_scheduled_shadow_targets_for_tier(items: list[ScheduledShadowTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_fallback_evaluation_tiers_from_target(
    items: list[ScheduledShadowTarget],
) -> list[FallbackEvaluationTier]:
    out: list[FallbackEvaluationTier] = []
    for item in items:
        derived = new_fallback_evaluation_tier(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_fallback_evaluation_tier(item: FallbackEvaluationTier) -> str:
    return weighted_shadow_milestone_bucket(item.weighted_value())
