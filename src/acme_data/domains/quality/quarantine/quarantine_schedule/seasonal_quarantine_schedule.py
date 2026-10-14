"""Seasonal quarantine schedules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalQuarantineScheduleStatus(StrEnum):
    """Where a seasonal quarantine schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalQuarantineSchedule:
    """A seasonal quarantine schedule. Its code is unique within a tenant."""

    code: str
    label: str
    weight: float
    duration_minutes: int
    accuracy: float
    threshold: float
    created_at: int
    name: str
    status: SeasonalQuarantineScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQuarantineScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQuarantineScheduleStatus) -> bool:
        match self.status:
            case SeasonalQuarantineScheduleStatus.OPEN:
                match next_:
                    case SeasonalQuarantineScheduleStatus.IN_REVIEW | SeasonalQuarantineScheduleStatus.RESOLVED:
                        return True
                return False
            case SeasonalQuarantineScheduleStatus.IN_REVIEW:
                return next_ == SeasonalQuarantineScheduleStatus.REOPENED or next_ == SeasonalQuarantineScheduleStatus.ARCHIVED
            case SeasonalQuarantineScheduleStatus.RESOLVED:
                match next_:
                    case SeasonalQuarantineScheduleStatus.REOPENED | SeasonalQuarantineScheduleStatus.ARCHIVED:
                        return True
                return False
            case SeasonalQuarantineScheduleStatus.REOPENED:
                return next_ == SeasonalQuarantineScheduleStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalQuarantineScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal quarantine schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(self.accuracy * self.threshold, 2)

    def copy(self) -> SeasonalQuarantineSchedule:
        return SeasonalQuarantineSchedule(
            code=self.code,
            label=self.label,
            weight=self.weight,
            duration_minutes=self.duration_minutes,
            accuracy=self.accuracy,
            threshold=self.threshold,
            created_at=self.created_at,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_quarantine_schedule(code: str, label: str) -> SeasonalQuarantineSchedule:
    """Starts a seasonal quarantine schedule in status open."""
    return SeasonalQuarantineSchedule(
        code=code,
        label=label,
        weight=0.0,
        duration_minutes=0,
        accuracy=0.0,
        threshold=0.0,
        created_at=0,
        name="",
        status=SeasonalQuarantineScheduleStatus.OPEN,
    )


class SeasonalQuarantineScheduleRule(Protocol):
    """A rule a seasonal quarantine schedule must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQuarantineSchedule) -> list[str]: ...


@dataclass
class SeasonalQuarantineScheduleRequiredLabelRule:
    message: str

    def check(self, item: SeasonalQuarantineSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQuarantineScheduleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalQuarantineSchedule) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class SeasonalQuarantineScheduleCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalQuarantineSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalQuarantineScheduleRequiredCodeRule:
    message: str

    def check(self, item: SeasonalQuarantineSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQuarantineScheduleNameLengthRule:
    max_length: int

    def check(self, item: SeasonalQuarantineSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQuarantineScheduleRequiredNameRule:
    message: str

    def check(self, item: SeasonalQuarantineSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQuarantineScheduleValidator:
    """Runs every rule of a seasonal quarantine schedule."""

    rules: list[SeasonalQuarantineScheduleRule]

    def validate(self, item: SeasonalQuarantineSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalQuarantineSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQuarantineSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_quarantine_schedule_validator() -> SeasonalQuarantineScheduleValidator:
    return SeasonalQuarantineScheduleValidator(
        rules=[SeasonalQuarantineScheduleRequiredLabelRule(message="seasonal quarantine schedule needs this field"), SeasonalQuarantineScheduleAccuracyRangeRule(min=2.4, max=2263.4), SeasonalQuarantineScheduleCodePrefixRule(prefix="X"), SeasonalQuarantineScheduleRequiredCodeRule(message="seasonal quarantine schedule needs an entry"), SeasonalQuarantineScheduleNameLengthRule(max_length=120), SeasonalQuarantineScheduleRequiredNameRule(message="seasonal quarantine schedule needs this field")],
    )


class SeasonalQuarantineScheduleStore(Protocol):
    """Keeps seasonal quarantine schedules by code."""

    def find(self, code: str) -> SeasonalQuarantineSchedule | None: ...

    def save(self, item: SeasonalQuarantineSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalQuarantineSchedule]: ...


@dataclass
class MemorySeasonalQuarantineScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalQuarantineSchedule]
    order: list[str]

    def find(self, code: str) -> SeasonalQuarantineSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalQuarantineSchedule) -> None:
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

    def list(self) -> list[SeasonalQuarantineSchedule]:
        out: list[SeasonalQuarantineSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_quarantine_schedule_store() -> SeasonalQuarantineScheduleStore:
    return MemorySeasonalQuarantineScheduleStore(items={}, order=[])


@dataclass
class CachedSeasonalQuarantineScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalQuarantineScheduleStore
    entries: dict[str, SeasonalQuarantineSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalQuarantineSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalQuarantineSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalQuarantineSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalQuarantineSchedule]:
        return self.inner.list()


def new_cached_seasonal_quarantine_schedule_store(
    inner: MemorySeasonalQuarantineScheduleStore,
    ttl: int,
    clock: Clock,
) -> SeasonalQuarantineScheduleStore:
    return CachedSeasonalQuarantineScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalQuarantineScheduleQuery:
    """Selects seasonal quarantine schedules. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalQuarantineSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalQuarantineSchedule]) -> list[SeasonalQuarantineSchedule]:
        matched: list[SeasonalQuarantineSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_quarantine_schedules(
    store: SeasonalQuarantineScheduleStore,
    query: SeasonalQuarantineScheduleQuery,
) -> list[SeasonalQuarantineSchedule]:
    return query.apply(store.list())


class SeasonalQuarantineScheduleModifier(Protocol):
    """One step of the seasonal quarantine schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalQuarantineSchedule, value: float) -> float: ...


@dataclass
class LabelSeasonalQuarantineScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalQuarantineSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSeasonalQuarantineScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalQuarantineSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalQuarantineScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalQuarantineSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalQuarantineScheduleEngine:
    """Runs the seasonal quarantine schedule steps in order and keeps a trace of each."""

    steps: list[SeasonalQuarantineScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalQuarantineSchedule) -> float:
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

    def evaluate_all(self, items: list[SeasonalQuarantineSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_quarantine_schedule_engine() -> SeasonalQuarantineScheduleEngine:
    return SeasonalQuarantineScheduleEngine(
        steps=[LabelSeasonalQuarantineScheduleAdjuster(factors={"central": 1.35, "west": 0.92}), PercentSeasonalQuarantineScheduleAdjuster(percent=-19.0), TieredSeasonalQuarantineScheduleAdjuster(bounds=[1200.0, 4482.0, 6594.0], rates=[0.97, 0.83, 0.84])],
        trace=[],
        floor=4.4,
        ceiling=39431.4,
    )


@dataclass
class SeasonalQuarantineScheduleView:
    """How screens and exports show a seasonal quarantine schedule."""

    code: str
    label_text: str
    weight: str
    duration_minutes_text: str
    accuracy: str
    threshold: str
    created_at_text: str
    name: str
    status_label: str


def to_seasonal_quarantine_schedule_view(item: SeasonalQuarantineSchedule) -> SeasonalQuarantineScheduleView:
    return SeasonalQuarantineScheduleView(
        code=item.code,
        label_text=item.label,
        weight=format(item.weight, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        accuracy=format(item.accuracy, ".2f"),
        threshold=format(item.threshold, ".2f"),
        created_at_text=str(item.created_at),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_quarantine_schedule_views(
    items: list[SeasonalQuarantineSchedule],
) -> list[SeasonalQuarantineScheduleView]:
    views: list[SeasonalQuarantineScheduleView] = []
    for item in items:
        views.append(to_seasonal_quarantine_schedule_view(item))
    return views


def sum_seasonal_quarantine_schedule_view(view: SeasonalQuarantineScheduleView) -> float:
    parsed_weight = float(view.weight)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_weight + float(parsed_duration_minutes) + parsed_accuracy


@dataclass
class SeasonalQuarantineScheduleReport:
    """Totals of seasonal quarantine schedules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_seasonal_quarantine_schedule_report(
    title: str,
    items: list[SeasonalQuarantineSchedule],
    clock: Clock,
) -> SeasonalQuarantineScheduleReport:
    groups: dict[str, list[SeasonalQuarantineSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalQuarantineSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return SeasonalQuarantineScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalQuarantineScheduleService:
    """Moves seasonal quarantine schedules through their life cycle and keeps a journal of what it did."""

    store: SeasonalQuarantineScheduleStore
    validator: SeasonalQuarantineScheduleValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalQuarantineScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal quarantine schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalQuarantineScheduleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal quarantine schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalQuarantineScheduleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal quarantine schedule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_quarantine_schedule_service(
    store: SeasonalQuarantineScheduleStore,
    clock: Clock,
) -> SeasonalQuarantineScheduleService:
    return SeasonalQuarantineScheduleService(
        store=store,
        validator=default_seasonal_quarantine_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_quarantine_schedule_engine(),
    )


def seasonal_quarantine_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_seasonal_quarantine_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-quarantine-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_seasonal_quarantine_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_seasonal_quarantine_schedule(score: float) -> str:
    """Names the band a seasonal quarantine schedule score falls in."""
    if score < 14.1:
        return "ok"
    if score < 15.2:
        return "critical"
    if score < 24.8:
        return "watch"
    if score < 44.3:
        return "high"
    return "low"
