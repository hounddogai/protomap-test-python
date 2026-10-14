"""Measure tiers: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MeasureTierStatus(StrEnum):
    """Where a measure tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MeasureTier:
    """The record of a measure tier and its current status."""

    code: str
    label: str
    segment: str
    approved: bool
    attempts: int
    locale: str
    maximum: float
    source: str
    tags: list[str]
    threshold: float
    status: MeasureTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MeasureTierStatus) -> bool:
        match self.status:
            case MeasureTierStatus.PROPOSED:
                match next_:
                    case MeasureTierStatus.REJECTED:
                        return True
                return False
            case MeasureTierStatus.APPROVED:
                match next_:
                    case MeasureTierStatus.WITHDRAWN:
                        return True
                return False
            case MeasureTierStatus.REJECTED:
                return next_ == MeasureTierStatus.WITHDRAWN
        return False

    def move_to(self, next_: MeasureTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.attempts) + self.maximum, 2)

    def copy(self) -> MeasureTier:
        return MeasureTier(
            code=self.code,
            label=self.label,
            segment=self.segment,
            approved=self.approved,
            attempts=self.attempts,
            locale=self.locale,
            maximum=self.maximum,
            source=self.source,
            tags=self.tags,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_measure_tier(code: str, label: str) -> MeasureTier:
    """Starts a measure tier in status proposed."""
    return MeasureTier(
        code=code,
        label=label,
        segment="",
        approved=False,
        attempts=0,
        locale="",
        maximum=0.0,
        source="",
        tags=[],
        threshold=0.0,
        status=MeasureTierStatus.PROPOSED,
    )


class MeasureTierRule(Protocol):
    """A rule a measure tier must pass. Check returns its problems, or none."""

    def check(self, item: MeasureTier) -> list[str]: ...


@dataclass
class MeasureTierLabelLengthRule:
    max_length: int

    def check(self, item: MeasureTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureTierSegmentLengthRule:
    max_length: int

    def check(self, item: MeasureTier) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureTierRequiredCodeRule:
    message: str

    def check(self, item: MeasureTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureTierAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: MeasureTier) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureTierValidator:
    """Runs every rule of a measure tier."""

    rules: list[MeasureTierRule]

    def validate(self, item: MeasureTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_tier_validator() -> MeasureTierValidator:
    return MeasureTierValidator(
        rules=[MeasureTierLabelLengthRule(max_length=1000), MeasureTierSegmentLengthRule(max_length=3600), MeasureTierRequiredCodeRule(message="measure tier needs this field"), MeasureTierAttemptsRangeRule(min=16, max=1000)],
    )


class MeasureTierStore(Protocol):
    """Keeps measure tiers by code."""

    def find(self, code: str) -> MeasureTier | None: ...

    def save(self, item: MeasureTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureTier]: ...


@dataclass
class MemoryMeasureTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureTier]
    order: list[str]

    def find(self, code: str) -> MeasureTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureTier) -> None:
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

    def list(self) -> list[MeasureTier]:
        out: list[MeasureTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_tier_store() -> MeasureTierStore:
    return MemoryMeasureTierStore(items={}, order=[])


@dataclass
class CachedMeasureTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureTierStore
    entries: dict[str, MeasureTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureTier]:
        return self.inner.list()


def new_cached_measure_tier_store(inner: MemoryMeasureTierStore, ttl: int, clock: Clock) -> MeasureTierStore:
    return CachedMeasureTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureTierQuery:
    """Selects measure tiers. Empty fields match all."""

    segment: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureTier) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureTier]) -> list[MeasureTier]:
        matched: list[MeasureTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_tiers(store: MeasureTierStore, query: MeasureTierQuery) -> list[MeasureTier]:
    return query.apply(store.list())


class MeasureTierStep(Protocol):
    """One step of the measure tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureTier, value: float) -> float: ...


@dataclass
class MinimumMeasureTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentMeasureTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: MeasureTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedMeasureTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMeasureTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingMeasureTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapMeasureTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MeasureTierEngine:
    """Runs the measure tier steps in order and keeps a trace of each."""

    steps: list[MeasureTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MeasureTier) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[MeasureTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_measure_tier_engine(flags: Registry) -> MeasureTierEngine:
    return MeasureTierEngine(
        steps=[MinimumMeasureTierAdjuster(minimum=9.3), SegmentMeasureTierAdjuster(factors={"west": 1.35, "north": 0.91, "central": 0.85}), FlaggedMeasureTierAdjuster(flags=flags, flag="measure-tier-scheduled", percent=8.5), TieredMeasureTierAdjuster(bounds=[7818.0, 8687.0], rates=[0.98, 0.85]), RoundingMeasureTierAdjuster(step=0.25), CapMeasureTierAdjuster(cap=20808.0)],
        trace=[],
        floor=3.2,
        ceiling=38993.5,
    )


@dataclass
class MeasureTierView:
    """How screens and exports show a measure tier."""

    code_text: str
    label: str
    segment_text: str
    approved: str
    attempts: str
    locale_text: str
    maximum: str
    source: str
    threshold: str
    status_label: str


def to_measure_tier_view(item: MeasureTier) -> MeasureTierView:
    return MeasureTierView(
        code_text=item.code,
        label=truncate(item.label, 40),
        segment_text=item.segment,
        approved=f"{item.approved}",
        attempts=str(item.attempts),
        locale_text=item.locale,
        maximum=format(item.maximum, ".2f"),
        source=item.source,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_measure_tier_views(items: list[MeasureTier]) -> list[MeasureTierView]:
    views: list[MeasureTierView] = []
    for item in items:
        views.append(to_measure_tier_view(item))
    return views


def sum_measure_tier_view(view: MeasureTierView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_maximum = float(view.maximum)
    parsed_threshold = float(view.threshold)
    return float(parsed_attempts) + parsed_maximum + parsed_threshold


@dataclass
class MeasureTierReport:
    """Totals of measure tiers by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_measure_tier_report(title: str, items: list[MeasureTier], clock: Clock) -> MeasureTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return MeasureTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MeasureTierService:
    """Moves measure tiers through their life cycle and keeps a journal of what it did."""

    store: MeasureTierStore
    validator: MeasureTierValidator
    clock: Clock
    journal: list[str]
    engine: MeasureTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureTierStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureTierStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure tier {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_measure_tier_service(store: MeasureTierStore, clock: Clock, flags: Registry) -> MeasureTierService:
    return MeasureTierService(
        store=store,
        validator=default_measure_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_tier_engine(flags),
    )


def normalize_measure_tier_code(code: str) -> str:
    """Puts a measure tier code in its canonical MT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MT-"):
        return clean
    return f"MT-{clean.replace(' ', '-')}"


def classify_measure_tier(score: float) -> str:
    """Names the band a measure tier score falls in."""
    if score < 37.6:
        return "watch"
    if score < 60.7:
        return "high"
    if score < 88.0:
        return "ok"
    return "low"


def measure_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_measure_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
