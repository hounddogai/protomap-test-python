"""Tiered connector cycles: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class TieredConnectorCycleStatus(StrEnum):
    """Where a tiered connector cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredConnectorCycle:
    """The record of a tiered connector cycle and its current status."""

    code: str
    name: str
    sample_rate: float
    contact_email: str
    unit: str
    model_id: str
    phone: str
    status: TieredConnectorCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredConnectorCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredConnectorCycleStatus) -> bool:
        match self.status:
            case TieredConnectorCycleStatus.NEW:
                return next_ == TieredConnectorCycleStatus.DONE or next_ == TieredConnectorCycleStatus.FAILED
            case TieredConnectorCycleStatus.QUEUED:
                return next_ == TieredConnectorCycleStatus.DONE
            case TieredConnectorCycleStatus.RUNNING:
                match next_:
                    case TieredConnectorCycleStatus.DONE | TieredConnectorCycleStatus.FAILED:
                        return True
                return False
            case TieredConnectorCycleStatus.DONE:
                return next_ == TieredConnectorCycleStatus.FAILED
        return False

    def move_to(self, next_: TieredConnectorCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered connector cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> TieredConnectorCycle:
        return TieredConnectorCycle(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            contact_email=self.contact_email,
            unit=self.unit,
            model_id=self.model_id,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_connector_cycle(code: str, name: str) -> TieredConnectorCycle:
    """Starts a tiered connector cycle in status new."""
    return TieredConnectorCycle(
        code=code,
        name=name,
        sample_rate=0.0,
        contact_email="",
        unit="",
        model_id="",
        phone="",
        status=TieredConnectorCycleStatus.NEW,
    )


class TieredConnectorCycleRule(Protocol):
    """A rule a tiered connector cycle must pass. Check returns its problems, or none."""

    def check(self, item: TieredConnectorCycle) -> list[str]: ...


@dataclass
class TieredConnectorCycleContactEmailLengthRule:
    max_length: int

    def check(self, item: TieredConnectorCycle) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConnectorCycleCodeLengthRule:
    max_length: int

    def check(self, item: TieredConnectorCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConnectorCycleCodePrefixRule:
    prefix: str

    def check(self, item: TieredConnectorCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredConnectorCycleNameLengthRule:
    max_length: int

    def check(self, item: TieredConnectorCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConnectorCycleAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: TieredConnectorCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is missing"]
        return []


@dataclass
class TieredConnectorCycleRequiredUnitRule:
    message: str

    def check(self, item: TieredConnectorCycle) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredConnectorCycleValidator:
    """Runs every rule of a tiered connector cycle."""

    rules: list[TieredConnectorCycleRule]

    def validate(self, item: TieredConnectorCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredConnectorCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredConnectorCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_connector_cycle_validator() -> TieredConnectorCycleValidator:
    return TieredConnectorCycleValidator(
        rules=[TieredConnectorCycleContactEmailLengthRule(max_length=86400), TieredConnectorCycleCodeLengthRule(max_length=16), TieredConnectorCycleCodePrefixRule(prefix="OPS"), TieredConnectorCycleNameLengthRule(max_length=64), TieredConnectorCycleAllowedPhoneRule(allowed=["manual", "seasonal"]), TieredConnectorCycleRequiredUnitRule(message="tiered connector cycle needs an entry")],
    )


class TieredConnectorCycleStore(Protocol):
    """Keeps tiered connector cycles by code."""

    def find(self, code: str) -> TieredConnectorCycle | None: ...

    def save(self, item: TieredConnectorCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredConnectorCycle]: ...


@dataclass
class MemoryTieredConnectorCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredConnectorCycle]
    order: list[str]

    def find(self, code: str) -> TieredConnectorCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredConnectorCycle) -> None:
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

    def list(self) -> list[TieredConnectorCycle]:
        out: list[TieredConnectorCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_connector_cycle_store() -> TieredConnectorCycleStore:
    return MemoryTieredConnectorCycleStore(items={}, order=[])


@dataclass
class CachedTieredConnectorCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredConnectorCycleStore
    entries: dict[str, TieredConnectorCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredConnectorCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredConnectorCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredConnectorCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredConnectorCycle]:
        return self.inner.list()


def new_cached_tiered_connector_cycle_store(
    inner: MemoryTieredConnectorCycleStore,
    ttl: int,
    clock: Clock,
) -> TieredConnectorCycleStore:
    return CachedTieredConnectorCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredConnectorCycleQuery:
    """Selects tiered connector cycles. Empty fields match all."""

    unit: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredConnectorCycle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredConnectorCycle]) -> list[TieredConnectorCycle]:
        matched: list[TieredConnectorCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_connector_cycles(
    store: TieredConnectorCycleStore,
    query: TieredConnectorCycleQuery,
) -> list[TieredConnectorCycle]:
    return query.apply(store.list())


class TieredConnectorCycleModifier(Protocol):
    """One step of the tiered connector cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredConnectorCycle, value: float) -> float: ...


@dataclass
class RoundingTieredConnectorCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredConnectorCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitTieredConnectorCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: TieredConnectorCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredConnectorCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredConnectorCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTieredConnectorCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredConnectorCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConnectorCycleEngine:
    """Runs the tiered connector cycle steps in order and keeps a trace of each."""

    steps: list[TieredConnectorCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredConnectorCycle) -> float:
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

    def evaluate_all(self, items: list[TieredConnectorCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_connector_cycle_engine() -> TieredConnectorCycleEngine:
    return TieredConnectorCycleEngine(
        steps=[RoundingTieredConnectorCycleAdjuster(step=0.5), UnitTieredConnectorCycleAdjuster(factors={"central": 0.74}), MinimumTieredConnectorCycleAdjuster(minimum=40.4), PercentTieredConnectorCycleAdjuster(percent=10.2)],
        trace=[],
        floor=5.0,
        ceiling=95700.2,
    )


@dataclass
class TieredConnectorCycleView:
    """How screens and exports show a tiered connector cycle."""

    code_text: str
    name: str
    sample_rate_text: str
    contact_email: str
    unit: str
    model_id_text: str
    phone: str
    status_label: str


def to_tiered_connector_cycle_view(item: TieredConnectorCycle) -> TieredConnectorCycleView:
    return TieredConnectorCycleView(
        code_text=truncate(item.code, 40),
        name=item.name,
        sample_rate_text=format(item.sample_rate, ".2f"),
        contact_email=truncate(item.contact_email, 80),
        unit=item.unit,
        model_id_text=truncate(item.model_id, 80),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_connector_cycle_views(items: list[TieredConnectorCycle]) -> list[TieredConnectorCycleView]:
    views: list[TieredConnectorCycleView] = []
    for item in items:
        views.append(to_tiered_connector_cycle_view(item))
    return views


def sum_tiered_connector_cycle_view(view: TieredConnectorCycleView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_sample_rate


def classify_tiered_connector_cycle(score: float) -> str:
    """Names the band a tiered connector cycle score falls in."""
    if score < 27.6:
        return "low"
    if score < 83.8:
        return "minimal"
    return "medium"


def tiered_connector_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_connector_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
