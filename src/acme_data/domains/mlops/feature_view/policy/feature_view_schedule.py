"""Feature view schedules: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.run_target.legacy_training_run_target import (
    LegacyTrainingRunTarget,
    normalize_legacy_training_run_target_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FeatureViewScheduleStatus(StrEnum):
    """Where a feature view schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FeatureViewSchedule:
    """A feature view schedule. Its code is unique within a tenant."""

    code: str
    label: str
    notes: str
    window_days: int
    external_ref: str
    ends_at: int
    category: str
    model_id: str
    starts_at: int
    owner_id: str
    weight: float
    status: FeatureViewScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewScheduleStatus) -> bool:
        match self.status:
            case FeatureViewScheduleStatus.NEW:
                match next_:
                    case FeatureViewScheduleStatus.QUEUED:
                        return True
                return False
            case FeatureViewScheduleStatus.QUEUED:
                return next_ == FeatureViewScheduleStatus.RUNNING or next_ == FeatureViewScheduleStatus.FAILED
            case FeatureViewScheduleStatus.RUNNING:
                match next_:
                    case FeatureViewScheduleStatus.FAILED:
                        return True
                return False
            case FeatureViewScheduleStatus.DONE:
                return next_ == FeatureViewScheduleStatus.FAILED
        return False

    def move_to(self, next_: FeatureViewScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'feature view schedule'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.window_days) + self.weight, 2)

    def copy(self) -> FeatureViewSchedule:
        return FeatureViewSchedule(
            code=self.code,
            label=self.label,
            notes=self.notes,
            window_days=self.window_days,
            external_ref=self.external_ref,
            ends_at=self.ends_at,
            category=self.category,
            model_id=self.model_id,
            starts_at=self.starts_at,
            owner_id=self.owner_id,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_feature_view_schedule(code: str, label: str) -> FeatureViewSchedule:
    """Starts a feature view schedule in status new."""
    return FeatureViewSchedule(
        code=code,
        label=label,
        notes="",
        window_days=0,
        external_ref="",
        ends_at=0,
        category="",
        model_id="",
        starts_at=0,
        owner_id="",
        weight=0.0,
        status=FeatureViewScheduleStatus.NEW,
    )


class FeatureViewScheduleRule(Protocol):
    """A rule a feature view schedule must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewSchedule) -> list[str]: ...


@dataclass
class FeatureViewScheduleEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewSchedule) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewScheduleWindowRule:
    max_span: int

    def check(self, item: FeatureViewSchedule) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class FeatureViewScheduleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: FeatureViewSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class FeatureViewScheduleRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewScheduleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewSchedule) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewScheduleValidator:
    """Runs every rule of a feature view schedule."""

    rules: list[FeatureViewScheduleRule]

    def validate(self, item: FeatureViewSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_schedule_validator() -> FeatureViewScheduleValidator:
    return FeatureViewScheduleValidator(
        rules=[FeatureViewScheduleEndsAtRangeRule(min=32, max=64), FeatureViewScheduleWindowRule(max_span=1000), FeatureViewScheduleAllowedLabelRule(allowed=["tiered", "pending"]), FeatureViewScheduleRequiredCodeRule(message="feature view schedule needs this field"), FeatureViewScheduleStartsAtRangeRule(min=32, max=3600)],
    )


class FeatureViewScheduleStore(Protocol):
    """Keeps feature view schedules by code."""

    def find(self, code: str) -> FeatureViewSchedule | None: ...

    def save(self, item: FeatureViewSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewSchedule]: ...


@dataclass
class MemoryFeatureViewScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewSchedule]
    order: list[str]

    def find(self, code: str) -> FeatureViewSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewSchedule) -> None:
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

    def list(self) -> list[FeatureViewSchedule]:
        out: list[FeatureViewSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_schedule_store() -> FeatureViewScheduleStore:
    return MemoryFeatureViewScheduleStore(items={}, order=[])


@dataclass
class CachedFeatureViewScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewScheduleStore
    entries: dict[str, FeatureViewSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewSchedule]:
        return self.inner.list()


def new_cached_feature_view_schedule_store(
    inner: MemoryFeatureViewScheduleStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewScheduleStore:
    return CachedFeatureViewScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewScheduleQuery:
    """Selects feature view schedules. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewSchedule]) -> list[FeatureViewSchedule]:
        matched: list[FeatureViewSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_schedules(
    store: FeatureViewScheduleStore,
    query: FeatureViewScheduleQuery,
) -> list[FeatureViewSchedule]:
    return query.apply(store.list())


class FeatureViewScheduleAdjuster(Protocol):
    """One step of the feature view schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewSchedule, value: float) -> float: ...


@dataclass
class RoundingFeatureViewScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryFeatureViewScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: FeatureViewSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapFeatureViewScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FeatureViewScheduleEngine:
    """Runs the feature view schedule steps in order and keeps a trace of each."""

    steps: list[FeatureViewScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FeatureViewSchedule) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[FeatureViewSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_feature_view_schedule_engine() -> FeatureViewScheduleEngine:
    return FeatureViewScheduleEngine(
        steps=[RoundingFeatureViewScheduleAdjuster(step=0.1), CategoryFeatureViewScheduleAdjuster(factors={"east": 1.32, "central": 1.31, "north": 1.28}), CapFeatureViewScheduleAdjuster(cap=8874.0)],
        trace=[],
        floor=2.6,
        ceiling=58577.0,
    )


@dataclass
class FeatureViewScheduleView:
    """How screens and exports show a feature view schedule."""

    code: str
    label: str
    notes: str
    window_days: str
    external_ref: str
    ends_at: str
    category: str
    model_id: str
    starts_at_text: str
    owner_id_text: str
    weight_text: str
    status_label: str


def to_feature_view_schedule_view(item: FeatureViewSchedule) -> FeatureViewScheduleView:
    return FeatureViewScheduleView(
        code=item.code,
        label=item.label,
        notes=item.notes,
        window_days=str(item.window_days),
        external_ref=item.external_ref,
        ends_at=str(item.ends_at),
        category=truncate(item.category, 64),
        model_id=item.model_id,
        starts_at_text=str(item.starts_at),
        owner_id_text=truncate(item.owner_id, 40),
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_schedule_views(items: list[FeatureViewSchedule]) -> list[FeatureViewScheduleView]:
    views: list[FeatureViewScheduleView] = []
    for item in items:
        views.append(to_feature_view_schedule_view(item))
    return views


def sum_feature_view_schedule_view(view: FeatureViewScheduleView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_ends_at = int(view.ends_at)
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_window_days) + float(parsed_ends_at) + float(parsed_starts_at)


@dataclass
class FeatureViewScheduleReport:
    """Totals of feature view schedules by category."""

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


def build_feature_view_schedule_report(
    title: str,
    items: list[FeatureViewSchedule],
    clock: Clock,
) -> FeatureViewScheduleReport:
    groups: dict[str, list[FeatureViewSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return FeatureViewScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_feature_view_schedule_code(code: str) -> str:
    """Puts a feature view schedule code in its canonical FVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVS-"):
        return clean
    return f"FVS-{clean.replace(' ', '-')}"


def feature_view_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_feature_view_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_feature_view_schedule(score: float) -> str:
    """Names the band a feature view schedule score falls in."""
    if score < 16.4:
        return "critical"
    if score < 43.3:
        return "ok"
    if score < 95.0:
        return "minimal"
    return "elevated"


def summarize_legacy_training_run_targets_for_schedule(items: list[LegacyTrainingRunTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_feature_view_schedules_from_target(items: list[LegacyTrainingRunTarget]) -> list[FeatureViewSchedule]:
    out: list[FeatureViewSchedule] = []
    for item in items:
        derived = new_feature_view_schedule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_feature_view_schedule(item: FeatureViewSchedule) -> str:
    return normalize_legacy_training_run_target_code(item.code)
