"""Weighted exposure overrides: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class WeightedExposureOverrideStatus(StrEnum):
    """Where a weighted exposure override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedExposureOverride:
    """A weighted exposure override as the exposure team keeps it."""

    code: str
    label: str
    sequence: int
    retries: int
    segment: str
    status: WeightedExposureOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExposureOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedExposureOverrideStatus) -> bool:
        match self.status:
            case WeightedExposureOverrideStatus.CREATED:
                match next_:
                    case WeightedExposureOverrideStatus.VALIDATED | WeightedExposureOverrideStatus.RETIRED:
                        return True
                return False
            case WeightedExposureOverrideStatus.VALIDATED:
                match next_:
                    case WeightedExposureOverrideStatus.PUBLISHED:
                        return True
                return False
            case WeightedExposureOverrideStatus.PUBLISHED:
                match next_:
                    case WeightedExposureOverrideStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExposureOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted exposure override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted exposure override'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.retries) - float(self.sequence), 2)

    def copy(self) -> WeightedExposureOverride:
        return WeightedExposureOverride(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            retries=self.retries,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_exposure_override(code: str, label: str) -> WeightedExposureOverride:
    """Starts a weighted exposure override in status created."""
    return WeightedExposureOverride(
        code=code,
        label=label,
        sequence=0,
        retries=0,
        segment="",
        status=WeightedExposureOverrideStatus.CREATED,
    )


class WeightedExposureOverrideRule(Protocol):
    """A rule a weighted exposure override must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExposureOverride) -> list[str]: ...


@dataclass
class WeightedExposureOverrideSequenceRangeRule:
    min: int
    max: int

    def check(self, item: WeightedExposureOverride) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedExposureOverrideSegmentLengthRule:
    max_length: int

    def check(self, item: WeightedExposureOverride) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExposureOverrideLabelLengthRule:
    max_length: int

    def check(self, item: WeightedExposureOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExposureOverrideRequiredSegmentRule:
    message: str

    def check(self, item: WeightedExposureOverride) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExposureOverrideCodePrefixRule:
    prefix: str

    def check(self, item: WeightedExposureOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedExposureOverrideValidator:
    """Runs every rule of a weighted exposure override."""

    rules: list[WeightedExposureOverrideRule]

    def validate(self, item: WeightedExposureOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedExposureOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExposureOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_exposure_override_validator() -> WeightedExposureOverrideValidator:
    return WeightedExposureOverrideValidator(
        rules=[WeightedExposureOverrideSequenceRangeRule(min=255, max=255), WeightedExposureOverrideSegmentLengthRule(max_length=86400), WeightedExposureOverrideLabelLengthRule(max_length=80), WeightedExposureOverrideRequiredSegmentRule(message="weighted exposure override needs an entry"), WeightedExposureOverrideCodePrefixRule(prefix="OPS")],
    )


class WeightedExposureOverrideStore(Protocol):
    """Keeps weighted exposure overrides by code."""

    def find(self, code: str) -> WeightedExposureOverride | None: ...

    def save(self, item: WeightedExposureOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExposureOverride]: ...


@dataclass
class MemoryWeightedExposureOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExposureOverride]
    order: list[str]

    def find(self, code: str) -> WeightedExposureOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExposureOverride) -> None:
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

    def list(self) -> list[WeightedExposureOverride]:
        out: list[WeightedExposureOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_exposure_override_store() -> WeightedExposureOverrideStore:
    return MemoryWeightedExposureOverrideStore(items={}, order=[])


@dataclass
class CachedWeightedExposureOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExposureOverrideStore
    entries: dict[str, WeightedExposureOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExposureOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExposureOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExposureOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExposureOverride]:
        return self.inner.list()


def new_cached_weighted_exposure_override_store(
    inner: MemoryWeightedExposureOverrideStore,
    ttl: int,
    clock: Clock,
) -> WeightedExposureOverrideStore:
    return CachedWeightedExposureOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExposureOverrideQuery:
    """Selects weighted exposure overrides. Empty fields match all."""

    segment: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExposureOverride) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExposureOverride]) -> list[WeightedExposureOverride]:
        matched: list[WeightedExposureOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_exposure_overrides(
    store: WeightedExposureOverrideStore,
    query: WeightedExposureOverrideQuery,
) -> list[WeightedExposureOverride]:
    return query.apply(store.list())


class WeightedExposureOverrideFactor(Protocol):
    """One step of the weighted exposure override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExposureOverride, value: float) -> float: ...


@dataclass
class FlaggedWeightedExposureOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedExposureOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWeightedExposureOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedExposureOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedExposureOverrideRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: WeightedExposureOverride, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class MinimumWeightedExposureOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExposureOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapWeightedExposureOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedExposureOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedExposureOverrideEngine:
    """Runs the weighted exposure override steps in order and keeps a trace of each."""

    steps: list[WeightedExposureOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedExposureOverride) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[WeightedExposureOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_exposure_override_engine(flags: Registry) -> WeightedExposureOverrideEngine:
    return WeightedExposureOverrideEngine(
        steps=[FlaggedWeightedExposureOverrideAdjuster(flags=flags, flag="weighted-exposure-override-scheduled", percent=5.0), PercentWeightedExposureOverrideAdjuster(percent=7.5), WeightedExposureOverrideRetriesOffsetAdjuster(weight=0.9), MinimumWeightedExposureOverrideAdjuster(minimum=36.6), CapWeightedExposureOverrideAdjuster(cap=43762.0)],
        trace=[],
        floor=3.9,
        ceiling=78791.4,
    )


@dataclass
class WeightedExposureOverrideView:
    """How screens and exports show a weighted exposure override."""

    code_text: str
    label: str
    sequence_text: str
    retries: str
    segment_text: str
    status_label: str


def to_weighted_exposure_override_view(item: WeightedExposureOverride) -> WeightedExposureOverrideView:
    return WeightedExposureOverrideView(
        code_text=item.code,
        label=item.label,
        sequence_text=str(item.sequence),
        retries=str(item.retries),
        segment_text=truncate(item.segment, 64),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_exposure_override_views(
    items: list[WeightedExposureOverride],
) -> list[WeightedExposureOverrideView]:
    views: list[WeightedExposureOverrideView] = []
    for item in items:
        views.append(to_weighted_exposure_override_view(item))
    return views


def sum_weighted_exposure_override_view(view: WeightedExposureOverrideView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_retries = int(view.retries)
    return float(parsed_sequence) + float(parsed_retries)


def weighted_exposure_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47192.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47192.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_exposure_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_exposure_override_code(code: str) -> str:
    """Puts a weighted exposure override code in its canonical WEO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WEO-"):
        return clean
    return f"WEO-{clean.replace(' ', '-')}"
