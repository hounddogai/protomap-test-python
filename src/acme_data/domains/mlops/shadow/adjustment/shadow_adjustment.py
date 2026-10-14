"""Shadow adjustments: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ShadowAdjustmentStatus(StrEnum):
    """Where a shadow adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ShadowAdjustment:
    """A shadow adjustment as the shadow team keeps it."""

    code: str
    name: str
    starts_at: int
    watermark: int
    minimum: float
    owner_team: str
    revision: int
    schema_version: int
    external_ref: str
    status: ShadowAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ShadowAdjustmentStatus) -> bool:
        match self.status:
            case ShadowAdjustmentStatus.IDLE:
                match next_:
                    case ShadowAdjustmentStatus.READY | ShadowAdjustmentStatus.DRAINING:
                        return True
                return False
            case ShadowAdjustmentStatus.WARMING:
                return next_ == ShadowAdjustmentStatus.READY
            case ShadowAdjustmentStatus.READY:
                match next_:
                    case ShadowAdjustmentStatus.STOPPED:
                        return True
                return False
            case ShadowAdjustmentStatus.DRAINING:
                return next_ == ShadowAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: ShadowAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'shadow adjustment'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.watermark) * float(self.schema_version), 2)

    def copy(self) -> ShadowAdjustment:
        return ShadowAdjustment(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            watermark=self.watermark,
            minimum=self.minimum,
            owner_team=self.owner_team,
            revision=self.revision,
            schema_version=self.schema_version,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_shadow_adjustment(code: str, name: str) -> ShadowAdjustment:
    """Starts a shadow adjustment in status idle."""
    return ShadowAdjustment(
        code=code,
        name=name,
        starts_at=0,
        watermark=0,
        minimum=0.0,
        owner_team="",
        revision=0,
        schema_version=0,
        external_ref="",
        status=ShadowAdjustmentStatus.IDLE,
    )


class ShadowAdjustmentRule(Protocol):
    """A rule a shadow adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ShadowAdjustment) -> list[str]: ...


@dataclass
class ShadowAdjustmentStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ShadowAdjustment) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowAdjustmentOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ShadowAdjustment) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowAdjustmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ShadowAdjustment) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: ShadowAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowAdjustmentValidator:
    """Runs every rule of a shadow adjustment."""

    rules: list[ShadowAdjustmentRule]

    def validate(self, item: ShadowAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_adjustment_validator() -> ShadowAdjustmentValidator:
    return ShadowAdjustmentValidator(
        rules=[ShadowAdjustmentStartsAtRangeRule(min=16, max=1000), ShadowAdjustmentOwnerTeamLengthRule(max_length=64), ShadowAdjustmentRevisionRangeRule(min=64, max=1000), ShadowAdjustmentCodeLengthRule(max_length=64)],
    )


class ShadowAdjustmentStore(Protocol):
    """Keeps shadow adjustments by code."""

    def find(self, code: str) -> ShadowAdjustment | None: ...

    def save(self, item: ShadowAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowAdjustment]: ...


@dataclass
class MemoryShadowAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowAdjustment]
    order: list[str]

    def find(self, code: str) -> ShadowAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowAdjustment) -> None:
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

    def list(self) -> list[ShadowAdjustment]:
        out: list[ShadowAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_adjustment_store() -> ShadowAdjustmentStore:
    return MemoryShadowAdjustmentStore(items={}, order=[])


@dataclass
class CachedShadowAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowAdjustmentStore
    entries: dict[str, ShadowAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowAdjustment]:
        return self.inner.list()


def new_cached_shadow_adjustment_store(
    inner: MemoryShadowAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ShadowAdjustmentStore:
    return CachedShadowAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowAdjustmentQuery:
    """Selects shadow adjustments. Empty fields match all."""

    owner_team: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowAdjustment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowAdjustment]) -> list[ShadowAdjustment]:
        matched: list[ShadowAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_adjustments(store: ShadowAdjustmentStore, query: ShadowAdjustmentQuery) -> list[ShadowAdjustment]:
    return query.apply(store.list())


class ShadowAdjustmentFactor(Protocol):
    """One step of the shadow adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowAdjustment, value: float) -> float: ...


@dataclass
class FlaggedShadowAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapShadowAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ShadowAdjustmentWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: ShadowAdjustment, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentShadowAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ShadowAdjustmentEngine:
    """Runs the shadow adjustment steps in order and keeps a trace of each."""

    steps: list[ShadowAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ShadowAdjustment) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_shadow_adjustment_engine(flags: Registry) -> ShadowAdjustmentEngine:
    return ShadowAdjustmentEngine(
        steps=[FlaggedShadowAdjustmentAdjuster(flags=flags, flag="shadow-adjustment-strict", percent=4.1), CapShadowAdjustmentAdjuster(cap=20607.0), ShadowAdjustmentWatermarkOffsetAdjuster(weight=0.59), PercentShadowAdjustmentAdjuster(percent=-19.9)],
        trace=[],
        floor=1.8,
        ceiling=38874.4,
    )


@dataclass
class ShadowAdjustmentView:
    """How screens and exports show a shadow adjustment."""

    code: str
    name_text: str
    starts_at: str
    watermark: str
    minimum: str
    owner_team: str
    revision: str
    schema_version: str
    external_ref: str
    status_label: str


def to_shadow_adjustment_view(item: ShadowAdjustment) -> ShadowAdjustmentView:
    return ShadowAdjustmentView(
        code=truncate(item.code, 80),
        name_text=truncate(item.name, 64),
        starts_at=str(item.starts_at),
        watermark=str(item.watermark),
        minimum=format(item.minimum, ".2f"),
        owner_team=truncate(item.owner_team, 80),
        revision=str(item.revision),
        schema_version=str(item.schema_version),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_shadow_adjustment_views(items: list[ShadowAdjustment]) -> list[ShadowAdjustmentView]:
    views: list[ShadowAdjustmentView] = []
    for item in items:
        views.append(to_shadow_adjustment_view(item))
    return views


def sum_shadow_adjustment_view(view: ShadowAdjustmentView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_watermark = int(view.watermark)
    parsed_minimum = float(view.minimum)
    return float(parsed_starts_at) + float(parsed_watermark) + parsed_minimum


def shadow_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def shadow_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22655.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22655.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_shadow_adjustment_code(code: str) -> str:
    """Puts a shadow adjustment code in its canonical SA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SA-"):
        return clean
    return f"SA-{clean.replace(' ', '-')}"


def probe_shadow_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
