"""Dimension preferences: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionPreferenceStatus(StrEnum):
    """Where a dimension preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DimensionPreference:
    """One dimension preference, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    watermark: int
    unit: str
    null_ratio: float
    segment: str
    starts_at: int
    window_days: int
    sequence: int
    job_id: str
    status: DimensionPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DimensionPreferenceStatus) -> bool:
        match self.status:
            case DimensionPreferenceStatus.PLANNED:
                return next_ == DimensionPreferenceStatus.SCHEDULED or next_ == DimensionPreferenceStatus.COMPLETED
            case DimensionPreferenceStatus.SCHEDULED:
                return next_ == DimensionPreferenceStatus.IN_PROGRESS
            case DimensionPreferenceStatus.IN_PROGRESS:
                match next_:
                    case DimensionPreferenceStatus.COMPLETED:
                        return True
                return False
            case DimensionPreferenceStatus.COMPLETED:
                match next_:
                    case DimensionPreferenceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.watermark) - float(self.sequence), 2)

    def copy(self) -> DimensionPreference:
        return DimensionPreference(
            code=self.code,
            title=self.title,
            channel=self.channel,
            watermark=self.watermark,
            unit=self.unit,
            null_ratio=self.null_ratio,
            segment=self.segment,
            starts_at=self.starts_at,
            window_days=self.window_days,
            sequence=self.sequence,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_dimension_preference(code: str, title: str) -> DimensionPreference:
    """Starts a dimension preference in status planned."""
    return DimensionPreference(
        code=code,
        title=title,
        channel="",
        watermark=0,
        unit="",
        null_ratio=0.0,
        segment="",
        starts_at=0,
        window_days=0,
        sequence=0,
        job_id="",
        status=DimensionPreferenceStatus.PLANNED,
    )


class DimensionPreferenceRule(Protocol):
    """A rule a dimension preference must pass. Check returns its problems, or none."""

    def check(self, item: DimensionPreference) -> list[str]: ...


@dataclass
class DimensionPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: DimensionPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionPreferenceRequiredTitleRule:
    message: str

    def check(self, item: DimensionPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionPreferenceAllowedUnitRule:
    allowed: list[str]

    def check(self, item: DimensionPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is out of range"]
        return []


@dataclass
class DimensionPreferenceValidator:
    """Runs every rule of a dimension preference."""

    rules: list[DimensionPreferenceRule]

    def validate(self, item: DimensionPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_preference_validator() -> DimensionPreferenceValidator:
    return DimensionPreferenceValidator(
        rules=[DimensionPreferenceCodeLengthRule(max_length=16), DimensionPreferenceRequiredTitleRule(message="dimension preference needs an entry"), DimensionPreferenceAllowedUnitRule(allowed=[])],
    )


class DimensionPreferenceStore(Protocol):
    """Keeps dimension preferences by code."""

    def find(self, code: str) -> DimensionPreference | None: ...

    def save(self, item: DimensionPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionPreference]: ...


@dataclass
class MemoryDimensionPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionPreference]
    order: list[str]

    def find(self, code: str) -> DimensionPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionPreference) -> None:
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

    def list(self) -> list[DimensionPreference]:
        out: list[DimensionPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_preference_store() -> DimensionPreferenceStore:
    return MemoryDimensionPreferenceStore(items={}, order=[])


@dataclass
class CachedDimensionPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionPreferenceStore
    entries: dict[str, DimensionPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionPreference]:
        return self.inner.list()


def new_cached_dimension_preference_store(
    inner: MemoryDimensionPreferenceStore,
    ttl: int,
    clock: Clock,
) -> DimensionPreferenceStore:
    return CachedDimensionPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DimensionPreferenceQuery:
    """Selects dimension preferences. Empty fields match all."""

    channel: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionPreference) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionPreference]) -> list[DimensionPreference]:
        matched: list[DimensionPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_preferences(
    store: DimensionPreferenceStore,
    query: DimensionPreferenceQuery,
) -> list[DimensionPreference]:
    return query.apply(store.list())


class DimensionPreferenceAdjuster(Protocol):
    """One step of the dimension preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionPreference, value: float) -> float: ...


@dataclass
class CapDimensionPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDimensionPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDimensionPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDimensionPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DimensionPreferenceEngine:
    """Runs the dimension preference steps in order and keeps a trace of each."""

    steps: list[DimensionPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DimensionPreference) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dimension_preference_engine(flags: Registry) -> DimensionPreferenceEngine:
    return DimensionPreferenceEngine(
        steps=[CapDimensionPreferenceAdjuster(cap=30067.0), PercentDimensionPreferenceAdjuster(percent=9.6), FlaggedDimensionPreferenceAdjuster(flags=flags, flag="dimension-preference-fallback", percent=5.3), RoundingDimensionPreferenceAdjuster(step=5.0)],
        trace=[],
        floor=3.4,
        ceiling=18654.2,
    )


@dataclass
class DimensionPreferenceReport:
    """Totals of dimension preferences by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_dimension_preference_report(
    title: str,
    items: list[DimensionPreference],
    clock: Clock,
) -> DimensionPreferenceReport:
    groups: dict[str, list[DimensionPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return DimensionPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DimensionPreferenceCoordinator:
    """Moves dimension preferences through their life cycle and keeps a journal of what it did."""

    store: DimensionPreferenceStore
    validator: DimensionPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: DimensionPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionPreferenceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionPreferenceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension preference {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_dimension_preference_coordinator(
    store: DimensionPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> DimensionPreferenceCoordinator:
    return DimensionPreferenceCoordinator(
        store=store,
        validator=default_dimension_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_preference_engine(flags),
    )


def normalize_dimension_preference_code(code: str) -> str:
    """Puts a dimension preference code in its canonical DP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DP-"):
        return clean
    return f"DP-{clean.replace(' ', '-')}"


def dimension_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93400.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93400.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_dimension_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_dimension_preference(score: float) -> str:
    """Names the band a dimension preference score falls in."""
    if score < 7.2:
        return "minimal"
    if score < 64.8:
        return "watch"
    if score < 91.4:
        return "elevated"
    if score < 91.8:
        return "ok"
    return "low"
