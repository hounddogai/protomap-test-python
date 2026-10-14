"""Tiered certification slots: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class TieredCertificationSlotStatus(StrEnum):
    """Where a tiered certification slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredCertificationSlot:
    """A tiered certification slot as the certification team keeps it."""

    code: str
    label: str
    drift: float
    discount: float
    null_ratio: float
    freshness_hours: int
    batch_size: int
    feature_name: str
    owner_team: str
    status: TieredCertificationSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCertificationSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredCertificationSlotStatus) -> bool:
        match self.status:
            case TieredCertificationSlotStatus.IDLE:
                return next_ == TieredCertificationSlotStatus.STOPPED
            case TieredCertificationSlotStatus.WARMING:
                return next_ == TieredCertificationSlotStatus.DRAINING or next_ == TieredCertificationSlotStatus.STOPPED
            case TieredCertificationSlotStatus.READY:
                return next_ == TieredCertificationSlotStatus.DRAINING
            case TieredCertificationSlotStatus.DRAINING:
                return next_ == TieredCertificationSlotStatus.STOPPED
        return False

    def move_to(self, next_: TieredCertificationSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered certification slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_load(self) -> float:
        return round(float(self.freshness_hours) * self.drift, 2)

    def copy(self) -> TieredCertificationSlot:
        return TieredCertificationSlot(
            code=self.code,
            label=self.label,
            drift=self.drift,
            discount=self.discount,
            null_ratio=self.null_ratio,
            freshness_hours=self.freshness_hours,
            batch_size=self.batch_size,
            feature_name=self.feature_name,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_certification_slot(code: str, label: str) -> TieredCertificationSlot:
    """Starts a tiered certification slot in status idle."""
    return TieredCertificationSlot(
        code=code,
        label=label,
        drift=0.0,
        discount=0.0,
        null_ratio=0.0,
        freshness_hours=0,
        batch_size=0,
        feature_name="",
        owner_team="",
        status=TieredCertificationSlotStatus.IDLE,
    )


class TieredCertificationSlotRule(Protocol):
    """A rule a tiered certification slot must pass. Check returns its problems, or none."""

    def check(self, item: TieredCertificationSlot) -> list[str]: ...


@dataclass
class TieredCertificationSlotCodeLengthRule:
    max_length: int

    def check(self, item: TieredCertificationSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCertificationSlotFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: TieredCertificationSlot) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredCertificationSlotFeatureNameLengthRule:
    max_length: int

    def check(self, item: TieredCertificationSlot) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCertificationSlotNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredCertificationSlot) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredCertificationSlotRequiredCodeRule:
    message: str

    def check(self, item: TieredCertificationSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCertificationSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredCertificationSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class TieredCertificationSlotValidator:
    """Runs every rule of a tiered certification slot."""

    rules: list[TieredCertificationSlotRule]

    def validate(self, item: TieredCertificationSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredCertificationSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCertificationSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_certification_slot_validator() -> TieredCertificationSlotValidator:
    return TieredCertificationSlotValidator(
        rules=[TieredCertificationSlotCodeLengthRule(max_length=120), TieredCertificationSlotFreshnessHoursRangeRule(min=120, max=120), TieredCertificationSlotFeatureNameLengthRule(max_length=120), TieredCertificationSlotNullRatioRangeRule(min=0.9, max=3826.1), TieredCertificationSlotRequiredCodeRule(message="tiered certification slot needs this field"), TieredCertificationSlotAllowedCodeRule(allowed=[])],
    )


class TieredCertificationSlotStore(Protocol):
    """Keeps tiered certification slots by code."""

    def find(self, code: str) -> TieredCertificationSlot | None: ...

    def save(self, item: TieredCertificationSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCertificationSlot]: ...


@dataclass
class MemoryTieredCertificationSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCertificationSlot]
    order: list[str]

    def find(self, code: str) -> TieredCertificationSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCertificationSlot) -> None:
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

    def list(self) -> list[TieredCertificationSlot]:
        out: list[TieredCertificationSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_certification_slot_store() -> TieredCertificationSlotStore:
    return MemoryTieredCertificationSlotStore(items={}, order=[])


@dataclass
class CachedTieredCertificationSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCertificationSlotStore
    entries: dict[str, TieredCertificationSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCertificationSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCertificationSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCertificationSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCertificationSlot]:
        return self.inner.list()


def new_cached_tiered_certification_slot_store(
    inner: MemoryTieredCertificationSlotStore,
    ttl: int,
    clock: Clock,
) -> TieredCertificationSlotStore:
    return CachedTieredCertificationSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCertificationSlotQuery:
    """Selects tiered certification slots. Empty fields match all."""

    owner_team: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCertificationSlot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCertificationSlot]) -> list[TieredCertificationSlot]:
        matched: list[TieredCertificationSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_certification_slots(
    store: TieredCertificationSlotStore,
    query: TieredCertificationSlotQuery,
) -> list[TieredCertificationSlot]:
    return query.apply(store.list())


class TieredCertificationSlotStep(Protocol):
    """One step of the tiered certification slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCertificationSlot, value: float) -> float: ...


@dataclass
class PercentTieredCertificationSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredCertificationSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredCertificationSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredCertificationSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamTieredCertificationSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TieredCertificationSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCertificationSlotFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: TieredCertificationSlot, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredCertificationSlotEngine:
    """Runs the tiered certification slot steps in order and keeps a trace of each."""

    steps: list[TieredCertificationSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredCertificationSlot) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredCertificationSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_certification_slot_engine(flags: Registry) -> TieredCertificationSlotEngine:
    return TieredCertificationSlotEngine(
        steps=[PercentTieredCertificationSlotAdjuster(percent=-7.2), FlaggedTieredCertificationSlotAdjuster(flags=flags, flag="tiered-certification-slot-capped", percent=2.9), OwnerTeamTieredCertificationSlotAdjuster(factors={"east": 0.91}), TieredCertificationSlotFreshnessHoursOffsetAdjuster(weight=1.71)],
        trace=[],
        floor=0.6,
        ceiling=85733.9,
    )


@dataclass
class TieredCertificationSlotView:
    """How screens and exports show a tiered certification slot."""

    code: str
    label: str
    drift: str
    discount: str
    null_ratio: str
    freshness_hours_text: str
    batch_size: str
    feature_name: str
    owner_team_text: str
    status_label: str


def to_tiered_certification_slot_view(item: TieredCertificationSlot) -> TieredCertificationSlotView:
    return TieredCertificationSlotView(
        code=item.code,
        label=item.label,
        drift=format(item.drift, ".2f"),
        discount=format(item.discount, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        batch_size=str(item.batch_size),
        feature_name=truncate(item.feature_name, 80),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_certification_slot_views(items: list[TieredCertificationSlot]) -> list[TieredCertificationSlotView]:
    views: list[TieredCertificationSlotView] = []
    for item in items:
        views.append(to_tiered_certification_slot_view(item))
    return views


def sum_tiered_certification_slot_view(view: TieredCertificationSlotView) -> float:
    parsed_drift = float(view.drift)
    parsed_discount = float(view.discount)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_drift + parsed_discount + parsed_null_ratio


@dataclass
class TieredCertificationSlotWorkflow:
    """Moves tiered certification slots through their life cycle and keeps a journal of what it did."""

    store: TieredCertificationSlotStore
    validator: TieredCertificationSlotValidator
    clock: Clock
    journal: list[str]
    engine: TieredCertificationSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered certification slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredCertificationSlotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered certification slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredCertificationSlotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered certification slot {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_tiered_certification_slot_workflow(
    store: TieredCertificationSlotStore,
    clock: Clock,
    flags: Registry,
) -> TieredCertificationSlotWorkflow:
    return TieredCertificationSlotWorkflow(
        store=store,
        validator=default_tiered_certification_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_certification_slot_engine(flags),
    )


def tiered_certification_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def tiered_certification_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def tiered_certification_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41695.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41695.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_certification_slot(score: float) -> str:
    """Names the band a tiered certification slot score falls in."""
    if score < 13.7:
        return "high"
    if score < 22.4:
        return "medium"
    if score < 75.6:
        return "ok"
    if score < 81.1:
        return "low"
    return "critical"
