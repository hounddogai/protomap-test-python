"""Adaptive export adjustments: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveExportAdjustmentStatus(StrEnum):
    """Where a adaptive export adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveExportAdjustment:
    """A adaptive export adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    sequence: int
    visible: bool
    ends_at: int
    ceiling: float
    schema_version: int
    summary: str
    channel: str
    job_id: str
    external_ref: str
    status: AdaptiveExportAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExportAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExportAdjustmentStatus) -> bool:
        match self.status:
            case AdaptiveExportAdjustmentStatus.IDLE:
                match next_:
                    case AdaptiveExportAdjustmentStatus.READY:
                        return True
                return False
            case AdaptiveExportAdjustmentStatus.WARMING:
                return next_ == AdaptiveExportAdjustmentStatus.READY or next_ == AdaptiveExportAdjustmentStatus.DRAINING
            case AdaptiveExportAdjustmentStatus.READY:
                return next_ == AdaptiveExportAdjustmentStatus.STOPPED
            case AdaptiveExportAdjustmentStatus.DRAINING:
                return next_ == AdaptiveExportAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveExportAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive export adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_load(self) -> float:
        return round(float(self.sequence) - float(self.ends_at), 2)

    def copy(self) -> AdaptiveExportAdjustment:
        return AdaptiveExportAdjustment(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            visible=self.visible,
            ends_at=self.ends_at,
            ceiling=self.ceiling,
            schema_version=self.schema_version,
            summary=self.summary,
            channel=self.channel,
            job_id=self.job_id,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_export_adjustment(code: str, name: str) -> AdaptiveExportAdjustment:
    """Starts a adaptive export adjustment in status idle."""
    return AdaptiveExportAdjustment(
        code=code,
        name=name,
        sequence=0,
        visible=False,
        ends_at=0,
        ceiling=0.0,
        schema_version=0,
        summary="",
        channel="",
        job_id="",
        external_ref="",
        status=AdaptiveExportAdjustmentStatus.IDLE,
    )


class AdaptiveExportAdjustmentRule(Protocol):
    """A rule a adaptive export adjustment must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExportAdjustment) -> list[str]: ...


@dataclass
class AdaptiveExportAdjustmentVisibleGuardRule:
    limit: int

    def check(self, item: AdaptiveExportAdjustment) -> list[str]:
        if item.visible and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while visible"]
        return []


@dataclass
class AdaptiveExportAdjustmentSummaryLengthRule:
    max_length: int

    def check(self, item: AdaptiveExportAdjustment) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExportAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveExportAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExportAdjustmentChannelLengthRule:
    max_length: int

    def check(self, item: AdaptiveExportAdjustment) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExportAdjustmentValidator:
    """Runs every rule of a adaptive export adjustment."""

    rules: list[AdaptiveExportAdjustmentRule]

    def validate(self, item: AdaptiveExportAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExportAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExportAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_export_adjustment_validator() -> AdaptiveExportAdjustmentValidator:
    return AdaptiveExportAdjustmentValidator(
        rules=[AdaptiveExportAdjustmentVisibleGuardRule(limit=80), AdaptiveExportAdjustmentSummaryLengthRule(max_length=32), AdaptiveExportAdjustmentCodeLengthRule(max_length=1000), AdaptiveExportAdjustmentChannelLengthRule(max_length=64)],
    )


class AdaptiveExportAdjustmentStore(Protocol):
    """Keeps adaptive export adjustments by code."""

    def find(self, code: str) -> AdaptiveExportAdjustment | None: ...

    def save(self, item: AdaptiveExportAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExportAdjustment]: ...


@dataclass
class MemoryAdaptiveExportAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExportAdjustment]
    order: list[str]

    def find(self, code: str) -> AdaptiveExportAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExportAdjustment) -> None:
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

    def list(self) -> list[AdaptiveExportAdjustment]:
        out: list[AdaptiveExportAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_export_adjustment_store() -> AdaptiveExportAdjustmentStore:
    return MemoryAdaptiveExportAdjustmentStore(items={}, order=[])


@dataclass
class CachedAdaptiveExportAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExportAdjustmentStore
    entries: dict[str, AdaptiveExportAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExportAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExportAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExportAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExportAdjustment]:
        return self.inner.list()


def new_cached_adaptive_export_adjustment_store(
    inner: MemoryAdaptiveExportAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExportAdjustmentStore:
    return CachedAdaptiveExportAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExportAdjustmentQuery:
    """Selects adaptive export adjustments. Empty fields match all."""

    channel: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExportAdjustment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExportAdjustment]) -> list[AdaptiveExportAdjustment]:
        matched: list[AdaptiveExportAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_export_adjustments(
    store: AdaptiveExportAdjustmentStore,
    query: AdaptiveExportAdjustmentQuery,
) -> list[AdaptiveExportAdjustment]:
    return query.apply(store.list())


class AdaptiveExportAdjustmentAdjuster(Protocol):
    """One step of the adaptive export adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExportAdjustment, value: float) -> float: ...


@dataclass
class TieredAdaptiveExportAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveExportAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveExportAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveExportAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveExportAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveExportAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveExportAdjustmentEngine:
    """Runs the adaptive export adjustment steps in order and keeps a trace of each."""

    steps: list[AdaptiveExportAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveExportAdjustment) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[AdaptiveExportAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_export_adjustment_engine(flags: Registry) -> AdaptiveExportAdjustmentEngine:
    return AdaptiveExportAdjustmentEngine(
        steps=[TieredAdaptiveExportAdjustmentAdjuster(bounds=[2130.0, 9900.0], rates=[1.16, 1.14]), RoundingAdaptiveExportAdjustmentAdjuster(step=1.0), FlaggedAdaptiveExportAdjustmentAdjuster(flags=flags, flag="adaptive-export-adjustment-tiered", percent=9.5)],
        trace=[],
        floor=3.4,
        ceiling=90664.5,
    )


@dataclass
class AdaptiveExportAdjustmentView:
    """How screens and exports show a adaptive export adjustment."""

    code: str
    name: str
    sequence: str
    visible_text: str
    ends_at_text: str
    ceiling_text: str
    schema_version: str
    summary_text: str
    channel: str
    job_id: str
    external_ref: str
    status_label: str


def to_adaptive_export_adjustment_view(item: AdaptiveExportAdjustment) -> AdaptiveExportAdjustmentView:
    return AdaptiveExportAdjustmentView(
        code=truncate(item.code, 40),
        name=item.name,
        sequence=str(item.sequence),
        visible_text=f"{item.visible}",
        ends_at_text=str(item.ends_at),
        ceiling_text=format(item.ceiling, ".2f"),
        schema_version=str(item.schema_version),
        summary_text=item.summary,
        channel=item.channel,
        job_id=item.job_id,
        external_ref=truncate(item.external_ref, 40),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_export_adjustment_views(
    items: list[AdaptiveExportAdjustment],
) -> list[AdaptiveExportAdjustmentView]:
    views: list[AdaptiveExportAdjustmentView] = []
    for item in items:
        views.append(to_adaptive_export_adjustment_view(item))
    return views


def sum_adaptive_export_adjustment_view(view: AdaptiveExportAdjustmentView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_ends_at = int(view.ends_at_text)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_sequence) + float(parsed_ends_at) + parsed_ceiling


@dataclass
class AdaptiveExportAdjustmentManager:
    """Moves adaptive export adjustments through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExportAdjustmentStore
    validator: AdaptiveExportAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveExportAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive export adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExportAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive export adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExportAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive export adjustment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_export_adjustment_manager(
    store: AdaptiveExportAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveExportAdjustmentManager:
    return AdaptiveExportAdjustmentManager(
        store=store,
        validator=default_adaptive_export_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_export_adjustment_engine(flags),
    )


def adaptive_export_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_adaptive_export_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_export_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
