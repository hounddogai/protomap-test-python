"""Lenient schedule cycles: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.agreement.fallback_export_threshold import (
    FallbackExportThreshold,
    fallback_export_threshold_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientScheduleCycleStatus(StrEnum):
    """Where a lenient schedule cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientScheduleCycle:
    """The record of a lenient schedule cycle and its current status."""

    code: str
    title: str
    notes: str
    unit: str
    sample_rate: float
    watermark: int
    visible: bool
    capacity: int
    timezone: str
    version: int
    status: LenientScheduleCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientScheduleCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientScheduleCycleStatus) -> bool:
        match self.status:
            case LenientScheduleCycleStatus.PROPOSED:
                return next_ == LenientScheduleCycleStatus.APPROVED or next_ == LenientScheduleCycleStatus.WITHDRAWN
            case LenientScheduleCycleStatus.APPROVED:
                match next_:
                    case LenientScheduleCycleStatus.REJECTED | LenientScheduleCycleStatus.WITHDRAWN:
                        return True
                return False
            case LenientScheduleCycleStatus.REJECTED:
                match next_:
                    case LenientScheduleCycleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientScheduleCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schedule cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(self.sample_rate + float(self.watermark), 2)

    def copy(self) -> LenientScheduleCycle:
        return LenientScheduleCycle(
            code=self.code,
            title=self.title,
            notes=self.notes,
            unit=self.unit,
            sample_rate=self.sample_rate,
            watermark=self.watermark,
            visible=self.visible,
            capacity=self.capacity,
            timezone=self.timezone,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_schedule_cycle(code: str, title: str) -> LenientScheduleCycle:
    """Starts a lenient schedule cycle in status proposed."""
    return LenientScheduleCycle(
        code=code,
        title=title,
        notes="",
        unit="",
        sample_rate=0.0,
        watermark=0,
        visible=False,
        capacity=0,
        timezone="",
        version=0,
        status=LenientScheduleCycleStatus.PROPOSED,
    )


class LenientScheduleCycleRule(Protocol):
    """A rule a lenient schedule cycle must pass. Check returns its problems, or none."""

    def check(self, item: LenientScheduleCycle) -> list[str]: ...


@dataclass
class LenientScheduleCycleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: LenientScheduleCycle) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class LenientScheduleCycleRequiredUnitRule:
    message: str

    def check(self, item: LenientScheduleCycle) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientScheduleCycleAllowedNotesRule:
    allowed: list[str]

    def check(self, item: LenientScheduleCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is above maximum"]
        return []


@dataclass
class LenientScheduleCycleValidator:
    """Runs every rule of a lenient schedule cycle."""

    rules: list[LenientScheduleCycleRule]

    def validate(self, item: LenientScheduleCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientScheduleCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientScheduleCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schedule_cycle_validator() -> LenientScheduleCycleValidator:
    return LenientScheduleCycleValidator(
        rules=[LenientScheduleCycleWatermarkRangeRule(min=32, max=32), LenientScheduleCycleRequiredUnitRule(message="lenient schedule cycle needs an entry"), LenientScheduleCycleAllowedNotesRule(allowed=["batched", "fallback", "default"])],
    )


class LenientScheduleCycleStore(Protocol):
    """Keeps lenient schedule cycles by code."""

    def find(self, code: str) -> LenientScheduleCycle | None: ...

    def save(self, item: LenientScheduleCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientScheduleCycle]: ...


@dataclass
class MemoryLenientScheduleCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientScheduleCycle]
    order: list[str]

    def find(self, code: str) -> LenientScheduleCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientScheduleCycle) -> None:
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

    def list(self) -> list[LenientScheduleCycle]:
        out: list[LenientScheduleCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_schedule_cycle_store() -> LenientScheduleCycleStore:
    return MemoryLenientScheduleCycleStore(items={}, order=[])


@dataclass
class CachedLenientScheduleCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientScheduleCycleStore
    entries: dict[str, LenientScheduleCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientScheduleCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientScheduleCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientScheduleCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientScheduleCycle]:
        return self.inner.list()


def new_cached_lenient_schedule_cycle_store(
    inner: MemoryLenientScheduleCycleStore,
    ttl: int,
    clock: Clock,
) -> LenientScheduleCycleStore:
    return CachedLenientScheduleCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientScheduleCycleQuery:
    """Selects lenient schedule cycles. Empty fields match all."""

    unit: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientScheduleCycle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientScheduleCycle]) -> list[LenientScheduleCycle]:
        matched: list[LenientScheduleCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_schedule_cycles(
    store: LenientScheduleCycleStore,
    query: LenientScheduleCycleQuery,
) -> list[LenientScheduleCycle]:
    return query.apply(store.list())


class LenientScheduleCycleAdjuster(Protocol):
    """One step of the lenient schedule cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientScheduleCycle, value: float) -> float: ...


@dataclass
class MinimumLenientScheduleCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientScheduleCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitLenientScheduleCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: LenientScheduleCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLenientScheduleCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientScheduleCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientScheduleCycleEngine:
    """Runs the lenient schedule cycle steps in order and keeps a trace of each."""

    steps: list[LenientScheduleCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientScheduleCycle) -> float:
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

    def evaluate_all(self, items: list[LenientScheduleCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_schedule_cycle_engine() -> LenientScheduleCycleEngine:
    return LenientScheduleCycleEngine(
        steps=[MinimumLenientScheduleCycleAdjuster(minimum=26.6), UnitLenientScheduleCycleAdjuster(factors={"east": 0.79}), TieredLenientScheduleCycleAdjuster(bounds=[4847.0, 5971.0, 7269.0], rates=[0.94, 0.92, 0.89])],
        trace=[],
        floor=1.4,
        ceiling=83996.5,
    )


@dataclass
class LenientScheduleCycleReport:
    """Totals of lenient schedule cycles by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_lenient_schedule_cycle_report(
    title: str,
    items: list[LenientScheduleCycle],
    clock: Clock,
) -> LenientScheduleCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientScheduleCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientScheduleCycleManager:
    """Moves lenient schedule cycles through their life cycle and keeps a journal of what it did."""

    store: LenientScheduleCycleStore
    validator: LenientScheduleCycleValidator
    clock: Clock
    journal: list[str]
    engine: LenientScheduleCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schedule cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientScheduleCycleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schedule cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientScheduleCycleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schedule cycle {code} not found")
        result = self.engine.price(item)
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


def new_lenient_schedule_cycle_manager(
    store: LenientScheduleCycleStore,
    clock: Clock,
) -> LenientScheduleCycleManager:
    return LenientScheduleCycleManager(
        store=store,
        validator=default_lenient_schedule_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_schedule_cycle_engine(),
    )


def lenient_schedule_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_lenient_schedule_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_lenient_schedule_cycle(score: float) -> str:
    """Names the band a lenient schedule cycle score falls in."""
    if score < 14.5:
        return "ok"
    if score < 23.9:
        return "medium"
    return "elevated"


def probe_lenient_schedule_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-schedule-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_fallback_export_thresholds_for_cycle(items: list[FallbackExportThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_lenient_schedule_cycles_from_threshold(
    items: list[FallbackExportThreshold],
) -> list[LenientScheduleCycle]:
    out: list[LenientScheduleCycle] = []
    for item in items:
        derived = new_lenient_schedule_cycle(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_lenient_schedule_cycle(item: LenientScheduleCycle) -> str:
    return fallback_export_threshold_bucket(item.weighted_load())
