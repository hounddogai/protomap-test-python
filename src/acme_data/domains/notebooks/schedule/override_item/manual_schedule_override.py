"""Manual schedule overrides: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.schedule.default_export_bundle import default_export_bundle_bucket
from acme_data.domains.notebooks.export_item.schedule.strict_export_schedule import StrictExportSchedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ManualScheduleOverrideStatus(StrEnum):
    """Where a manual schedule override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualScheduleOverride:
    """The record of a manual schedule override and its current status."""

    code: str
    label: str
    budget: float
    unit: str
    window_days: int
    maximum: float
    channel: str
    phone: str
    status: ManualScheduleOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualScheduleOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualScheduleOverrideStatus) -> bool:
        match self.status:
            case ManualScheduleOverrideStatus.REQUESTED:
                match next_:
                    case ManualScheduleOverrideStatus.REVOKED | ManualScheduleOverrideStatus.EXPIRED:
                        return True
                return False
            case ManualScheduleOverrideStatus.GRANTED:
                match next_:
                    case ManualScheduleOverrideStatus.REVOKED | ManualScheduleOverrideStatus.EXPIRED:
                        return True
                return False
            case ManualScheduleOverrideStatus.REVOKED:
                return next_ == ManualScheduleOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: ManualScheduleOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual schedule override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(self.maximum + self.budget, 2)

    def copy(self) -> ManualScheduleOverride:
        return ManualScheduleOverride(
            code=self.code,
            label=self.label,
            budget=self.budget,
            unit=self.unit,
            window_days=self.window_days,
            maximum=self.maximum,
            channel=self.channel,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_schedule_override(code: str, label: str) -> ManualScheduleOverride:
    """Starts a manual schedule override in status requested."""
    return ManualScheduleOverride(
        code=code,
        label=label,
        budget=0.0,
        unit="",
        window_days=0,
        maximum=0.0,
        channel="",
        phone="",
        status=ManualScheduleOverrideStatus.REQUESTED,
    )


class ManualScheduleOverrideRule(Protocol):
    """A rule a manual schedule override must pass. Check returns its problems, or none."""

    def check(self, item: ManualScheduleOverride) -> list[str]: ...


@dataclass
class ManualScheduleOverrideLabelLengthRule:
    max_length: int

    def check(self, item: ManualScheduleOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualScheduleOverrideChannelLengthRule:
    max_length: int

    def check(self, item: ManualScheduleOverride) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualScheduleOverrideCodePrefixRule:
    prefix: str

    def check(self, item: ManualScheduleOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualScheduleOverrideRequiredCodeRule:
    message: str

    def check(self, item: ManualScheduleOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualScheduleOverrideValidator:
    """Runs every rule of a manual schedule override."""

    rules: list[ManualScheduleOverrideRule]

    def validate(self, item: ManualScheduleOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualScheduleOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualScheduleOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_schedule_override_validator() -> ManualScheduleOverrideValidator:
    return ManualScheduleOverrideValidator(
        rules=[ManualScheduleOverrideLabelLengthRule(max_length=32), ManualScheduleOverrideChannelLengthRule(max_length=16), ManualScheduleOverrideCodePrefixRule(prefix="REF"), ManualScheduleOverrideRequiredCodeRule(message="manual schedule override needs this field")],
    )


class ManualScheduleOverrideStore(Protocol):
    """Keeps manual schedule overrides by code."""

    def find(self, code: str) -> ManualScheduleOverride | None: ...

    def save(self, item: ManualScheduleOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualScheduleOverride]: ...


@dataclass
class MemoryManualScheduleOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualScheduleOverride]
    order: list[str]

    def find(self, code: str) -> ManualScheduleOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualScheduleOverride) -> None:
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

    def list(self) -> list[ManualScheduleOverride]:
        out: list[ManualScheduleOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_schedule_override_store() -> ManualScheduleOverrideStore:
    return MemoryManualScheduleOverrideStore(items={}, order=[])


@dataclass
class CachedManualScheduleOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualScheduleOverrideStore
    entries: dict[str, ManualScheduleOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualScheduleOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualScheduleOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualScheduleOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualScheduleOverride]:
        return self.inner.list()


def new_cached_manual_schedule_override_store(
    inner: MemoryManualScheduleOverrideStore,
    ttl: int,
    clock: Clock,
) -> ManualScheduleOverrideStore:
    return CachedManualScheduleOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualScheduleOverrideQuery:
    """Selects manual schedule overrides. Empty fields match all."""

    unit: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualScheduleOverride) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualScheduleOverride]) -> list[ManualScheduleOverride]:
        matched: list[ManualScheduleOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_schedule_overrides(
    store: ManualScheduleOverrideStore,
    query: ManualScheduleOverrideQuery,
) -> list[ManualScheduleOverride]:
    return query.apply(store.list())


class ManualScheduleOverrideAdjuster(Protocol):
    """One step of the manual schedule override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualScheduleOverride, value: float) -> float: ...


@dataclass
class TieredManualScheduleOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualScheduleOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumManualScheduleOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualScheduleOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualScheduleOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualScheduleOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentManualScheduleOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualScheduleOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualScheduleOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualScheduleOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualScheduleOverrideEngine:
    """Runs the manual schedule override steps in order and keeps a trace of each."""

    steps: list[ManualScheduleOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualScheduleOverride) -> float:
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

    def evaluate_all(self, items: list[ManualScheduleOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_schedule_override_engine() -> ManualScheduleOverrideEngine:
    return ManualScheduleOverrideEngine(
        steps=[TieredManualScheduleOverrideAdjuster(bounds=[1845.0, 7552.0], rates=[0.89, 0.91]), MinimumManualScheduleOverrideAdjuster(minimum=41.6), RoundingManualScheduleOverrideAdjuster(step=1.0), PercentManualScheduleOverrideAdjuster(percent=6.9), CapManualScheduleOverrideAdjuster(cap=35187.0)],
        trace=[],
        floor=1.6,
        ceiling=80277.0,
    )


@dataclass
class ManualScheduleOverrideView:
    """How screens and exports show a manual schedule override."""

    code: str
    label: str
    budget: str
    unit_text: str
    window_days: str
    maximum: str
    channel: str
    phone_text: str
    status_label: str


def to_manual_schedule_override_view(item: ManualScheduleOverride) -> ManualScheduleOverrideView:
    return ManualScheduleOverrideView(
        code=item.code,
        label=item.label,
        budget=format(item.budget, ".2f"),
        unit_text=truncate(item.unit, 120),
        window_days=str(item.window_days),
        maximum=format(item.maximum, ".2f"),
        channel=item.channel,
        phone_text=truncate(item.phone, 120),
        status_label=f"{item.status}".upper(),
    )


def to_manual_schedule_override_views(items: list[ManualScheduleOverride]) -> list[ManualScheduleOverrideView]:
    views: list[ManualScheduleOverrideView] = []
    for item in items:
        views.append(to_manual_schedule_override_view(item))
    return views


def sum_manual_schedule_override_view(view: ManualScheduleOverrideView) -> float:
    parsed_budget = float(view.budget)
    parsed_window_days = int(view.window_days)
    parsed_maximum = float(view.maximum)
    return parsed_budget + float(parsed_window_days) + parsed_maximum


def manual_schedule_override_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_manual_schedule_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_schedule_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_strict_export_schedules_for_override(items: list[StrictExportSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_manual_schedule_overrides_from_schedule(
    items: list[StrictExportSchedule],
) -> list[ManualScheduleOverride]:
    out: list[ManualScheduleOverride] = []
    for item in items:
        derived = new_manual_schedule_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_manual_schedule_override(item: ManualScheduleOverride) -> str:
    return default_export_bundle_bucket(item.weighted_load())
