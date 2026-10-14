"""Manual throttle thresholds: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualThrottleThresholdStatus(StrEnum):
    """Where a manual throttle threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualThrottleThreshold:
    """One manual throttle threshold, with what the planners need to act on it."""

    code: str
    name: str
    external_ref: str
    window_days: int
    segment: str
    status: ManualThrottleThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualThrottleThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualThrottleThresholdStatus) -> bool:
        match self.status:
            case ManualThrottleThresholdStatus.DRAFT:
                match next_:
                    case ManualThrottleThresholdStatus.ACTIVE | ManualThrottleThresholdStatus.SUSPENDED:
                        return True
                return False
            case ManualThrottleThresholdStatus.PENDING:
                match next_:
                    case ManualThrottleThresholdStatus.SUSPENDED | ManualThrottleThresholdStatus.CLOSED:
                        return True
                return False
            case ManualThrottleThresholdStatus.ACTIVE:
                match next_:
                    case ManualThrottleThresholdStatus.SUSPENDED | ManualThrottleThresholdStatus.CLOSED:
                        return True
                return False
            case ManualThrottleThresholdStatus.SUSPENDED:
                match next_:
                    case ManualThrottleThresholdStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualThrottleThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual throttle threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> ManualThrottleThreshold:
        return ManualThrottleThreshold(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            window_days=self.window_days,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_throttle_threshold(code: str, name: str) -> ManualThrottleThreshold:
    """Starts a manual throttle threshold in status draft."""
    return ManualThrottleThreshold(
        code=code,
        name=name,
        external_ref="",
        window_days=0,
        segment="",
        status=ManualThrottleThresholdStatus.DRAFT,
    )


class ManualThrottleThresholdRule(Protocol):
    """A rule a manual throttle threshold must pass. Check returns its problems, or none."""

    def check(self, item: ManualThrottleThreshold) -> list[str]: ...


@dataclass
class ManualThrottleThresholdRequiredSegmentRule:
    message: str

    def check(self, item: ManualThrottleThreshold) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualThrottleThresholdRequiredExternalRefRule:
    message: str

    def check(self, item: ManualThrottleThreshold) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualThrottleThresholdWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualThrottleThreshold) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualThrottleThresholdRequiredNameRule:
    message: str

    def check(self, item: ManualThrottleThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualThrottleThresholdNameLengthRule:
    max_length: int

    def check(self, item: ManualThrottleThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualThrottleThresholdValidator:
    """Runs every rule of a manual throttle threshold."""

    rules: list[ManualThrottleThresholdRule]

    def validate(self, item: ManualThrottleThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualThrottleThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualThrottleThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_throttle_threshold_validator() -> ManualThrottleThresholdValidator:
    return ManualThrottleThresholdValidator(
        rules=[ManualThrottleThresholdRequiredSegmentRule(message="manual throttle threshold needs an entry"), ManualThrottleThresholdRequiredExternalRefRule(message="manual throttle threshold needs a value"), ManualThrottleThresholdWindowDaysRangeRule(min=120, max=3600), ManualThrottleThresholdRequiredNameRule(message="manual throttle threshold needs an entry"), ManualThrottleThresholdNameLengthRule(max_length=64)],
    )


class ManualThrottleThresholdStore(Protocol):
    """Keeps manual throttle thresholds by code."""

    def find(self, code: str) -> ManualThrottleThreshold | None: ...

    def save(self, item: ManualThrottleThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualThrottleThreshold]: ...


@dataclass
class MemoryManualThrottleThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualThrottleThreshold]
    order: list[str]

    def find(self, code: str) -> ManualThrottleThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualThrottleThreshold) -> None:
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

    def list(self) -> list[ManualThrottleThreshold]:
        out: list[ManualThrottleThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_throttle_threshold_store() -> ManualThrottleThresholdStore:
    return MemoryManualThrottleThresholdStore(items={}, order=[])


@dataclass
class CachedManualThrottleThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualThrottleThresholdStore
    entries: dict[str, ManualThrottleThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualThrottleThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualThrottleThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualThrottleThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualThrottleThreshold]:
        return self.inner.list()


def new_cached_manual_throttle_threshold_store(
    inner: MemoryManualThrottleThresholdStore,
    ttl: int,
    clock: Clock,
) -> ManualThrottleThresholdStore:
    return CachedManualThrottleThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualThrottleThresholdQuery:
    """Selects manual throttle thresholds. Empty fields match all."""

    segment: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualThrottleThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualThrottleThreshold]) -> list[ManualThrottleThreshold]:
        matched: list[ManualThrottleThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_throttle_thresholds(
    store: ManualThrottleThresholdStore,
    query: ManualThrottleThresholdQuery,
) -> list[ManualThrottleThreshold]:
    return query.apply(store.list())


class ManualThrottleThresholdStep(Protocol):
    """One step of the manual throttle threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualThrottleThreshold, value: float) -> float: ...


@dataclass
class MinimumManualThrottleThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualThrottleThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentManualThrottleThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualThrottleThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualThrottleThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualThrottleThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentManualThrottleThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ManualThrottleThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualThrottleThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualThrottleThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualThrottleThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualThrottleThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualThrottleThresholdEngine:
    """Runs the manual throttle threshold steps in order and keeps a trace of each."""

    steps: list[ManualThrottleThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualThrottleThreshold) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ManualThrottleThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_throttle_threshold_engine(flags: Registry) -> ManualThrottleThresholdEngine:
    return ManualThrottleThresholdEngine(
        steps=[MinimumManualThrottleThresholdAdjuster(minimum=25.5), PercentManualThrottleThresholdAdjuster(percent=22.2), RoundingManualThrottleThresholdAdjuster(step=5.0), SegmentManualThrottleThresholdAdjuster(factors={"west": 1.03, "east": 1.1}), FlaggedManualThrottleThresholdAdjuster(flags=flags, flag="manual-throttle-threshold-pending", percent=-7.8), CapManualThrottleThresholdAdjuster(cap=4194.0)],
        trace=[],
        floor=2.4,
        ceiling=20503.5,
    )


@dataclass
class ManualThrottleThresholdView:
    """How screens and exports show a manual throttle threshold."""

    code: str
    name_text: str
    external_ref: str
    window_days: str
    segment: str
    status_label: str


def to_manual_throttle_threshold_view(item: ManualThrottleThreshold) -> ManualThrottleThresholdView:
    return ManualThrottleThresholdView(
        code=truncate(item.code, 120),
        name_text=item.name,
        external_ref=item.external_ref,
        window_days=str(item.window_days),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_manual_throttle_threshold_views(items: list[ManualThrottleThreshold]) -> list[ManualThrottleThresholdView]:
    views: list[ManualThrottleThresholdView] = []
    for item in items:
        views.append(to_manual_throttle_threshold_view(item))
    return views


def sum_manual_throttle_threshold_view(view: ManualThrottleThresholdView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class ManualThrottleThresholdReport:
    """Totals of manual throttle thresholds by segment."""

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


def build_manual_throttle_threshold_report(
    title: str,
    items: list[ManualThrottleThreshold],
    clock: Clock,
) -> ManualThrottleThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualThrottleThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualThrottleThresholdService:
    """Moves manual throttle thresholds through their life cycle and keeps a journal of what it did."""

    store: ManualThrottleThresholdStore
    validator: ManualThrottleThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ManualThrottleThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual throttle threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualThrottleThresholdStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual throttle threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualThrottleThresholdStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual throttle threshold {code} not found")
        result = self.engine.compute(item)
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


def new_manual_throttle_threshold_service(
    store: ManualThrottleThresholdStore,
    clock: Clock,
    flags: Registry,
) -> ManualThrottleThresholdService:
    return ManualThrottleThresholdService(
        store=store,
        validator=default_manual_throttle_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_throttle_threshold_engine(flags),
    )


def merge_manual_throttle_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_throttle_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_manual_throttle_threshold_code(code: str) -> str:
    """Puts a manual throttle threshold code in its canonical MTT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MTT-"):
        return clean
    return f"MTT-{clean.replace(' ', '-')}"
