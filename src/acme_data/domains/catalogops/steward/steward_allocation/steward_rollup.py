"""Steward rollups: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StewardRollupStatus(StrEnum):
    """Where a steward rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StewardRollup:
    """The record of a steward rollup and its current status."""

    code: str
    label: str
    expires_at: int
    retries: int
    model_id: str
    watermark: int
    status: StewardRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StewardRollupStatus) -> bool:
        match self.status:
            case StewardRollupStatus.REQUESTED:
                match next_:
                    case StewardRollupStatus.EXPIRED:
                        return True
                return False
            case StewardRollupStatus.GRANTED:
                match next_:
                    case StewardRollupStatus.EXPIRED:
                        return True
                return False
            case StewardRollupStatus.REVOKED:
                return next_ == StewardRollupStatus.EXPIRED
        return False

    def move_to(self, next_: StewardRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.expires_at) * float(self.retries), 2)

    def copy(self) -> StewardRollup:
        return StewardRollup(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            retries=self.retries,
            model_id=self.model_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_steward_rollup(code: str, label: str) -> StewardRollup:
    """Starts a steward rollup in status requested."""
    return StewardRollup(
        code=code,
        label=label,
        expires_at=0,
        retries=0,
        model_id="",
        watermark=0,
        status=StewardRollupStatus.REQUESTED,
    )


class StewardRollupRule(Protocol):
    """A rule a steward rollup must pass. Check returns its problems, or none."""

    def check(self, item: StewardRollup) -> list[str]: ...


@dataclass
class StewardRollupRequiredModelIdRule:
    message: str

    def check(self, item: StewardRollup) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardRollupRequiredLabelRule:
    message: str

    def check(self, item: StewardRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardRollupCodePrefixRule:
    prefix: str

    def check(self, item: StewardRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardRollupAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: StewardRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is below minimum"]
        return []


@dataclass
class StewardRollupLabelLengthRule:
    max_length: int

    def check(self, item: StewardRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardRollupWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: StewardRollup) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardRollupValidator:
    """Runs every rule of a steward rollup."""

    rules: list[StewardRollupRule]

    def validate(self, item: StewardRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_rollup_validator() -> StewardRollupValidator:
    return StewardRollupValidator(
        rules=[StewardRollupRequiredModelIdRule(message="steward rollup needs this field"), StewardRollupRequiredLabelRule(message="steward rollup needs an entry"), StewardRollupCodePrefixRule(prefix="Q"), StewardRollupAllowedModelIdRule(allowed=["manual"]), StewardRollupLabelLengthRule(max_length=3600), StewardRollupWatermarkRangeRule(min=64, max=1000)],
    )


class StewardRollupStore(Protocol):
    """Keeps steward rollups by code."""

    def find(self, code: str) -> StewardRollup | None: ...

    def save(self, item: StewardRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardRollup]: ...


@dataclass
class MemoryStewardRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardRollup]
    order: list[str]

    def find(self, code: str) -> StewardRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardRollup) -> None:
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

    def list(self) -> list[StewardRollup]:
        out: list[StewardRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_rollup_store() -> StewardRollupStore:
    return MemoryStewardRollupStore(items={}, order=[])


@dataclass
class CachedStewardRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardRollupStore
    entries: dict[str, StewardRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardRollup]:
        return self.inner.list()


def new_cached_steward_rollup_store(inner: MemoryStewardRollupStore, ttl: int, clock: Clock) -> StewardRollupStore:
    return CachedStewardRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardRollupQuery:
    """Selects steward rollups. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardRollup]) -> list[StewardRollup]:
        matched: list[StewardRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_rollups(store: StewardRollupStore, query: StewardRollupQuery) -> list[StewardRollup]:
    return query.apply(store.list())


class StewardRollupAdjuster(Protocol):
    """One step of the steward rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardRollup, value: float) -> float: ...


@dataclass
class CapStewardRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentStewardRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStewardRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStewardRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStewardRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StewardRollupExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: StewardRollup, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class StewardRollupEngine:
    """Runs the steward rollup steps in order and keeps a trace of each."""

    steps: list[StewardRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StewardRollup) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[StewardRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_steward_rollup_engine(flags: Registry) -> StewardRollupEngine:
    return StewardRollupEngine(
        steps=[CapStewardRollupAdjuster(cap=27216.0), PercentStewardRollupAdjuster(percent=-6.2), FlaggedStewardRollupAdjuster(flags=flags, flag="steward-rollup-batched", percent=1.5), MinimumStewardRollupAdjuster(minimum=12.0), TieredStewardRollupAdjuster(bounds=[49.0, 98.0, 6546.0], rates=[1.05, 0.87, 0.82]), StewardRollupExpiresAtOffsetAdjuster(weight=1.83)],
        trace=[],
        floor=4.6,
        ceiling=73072.3,
    )


@dataclass
class StewardRollupView:
    """How screens and exports show a steward rollup."""

    code_text: str
    label: str
    expires_at_text: str
    retries: str
    model_id_text: str
    watermark: str
    status_label: str


def to_steward_rollup_view(item: StewardRollup) -> StewardRollupView:
    return StewardRollupView(
        code_text=item.code,
        label=truncate(item.label, 80),
        expires_at_text=str(item.expires_at),
        retries=str(item.retries),
        model_id_text=item.model_id,
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_steward_rollup_views(items: list[StewardRollup]) -> list[StewardRollupView]:
    views: list[StewardRollupView] = []
    for item in items:
        views.append(to_steward_rollup_view(item))
    return views


def sum_steward_rollup_view(view: StewardRollupView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_retries = int(view.retries)
    parsed_watermark = int(view.watermark)
    return float(parsed_expires_at) + float(parsed_retries) + float(parsed_watermark)


@dataclass
class StewardRollupReport:
    """Totals of steward rollups by label."""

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


def build_steward_rollup_report(title: str, items: list[StewardRollup], clock: Clock) -> StewardRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StewardRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StewardRollupCoordinator:
    """Moves steward rollups through their life cycle and keeps a journal of what it did."""

    store: StewardRollupStore
    validator: StewardRollupValidator
    clock: Clock
    journal: list[str]
    engine: StewardRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardRollupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardRollupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward rollup {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_steward_rollup_coordinator(
    store: StewardRollupStore,
    clock: Clock,
    flags: Registry,
) -> StewardRollupCoordinator:
    return StewardRollupCoordinator(
        store=store,
        validator=default_steward_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_rollup_engine(flags),
    )


def steward_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def steward_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
