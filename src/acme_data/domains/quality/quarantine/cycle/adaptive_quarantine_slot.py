"""Adaptive quarantine slots: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.adjustment.incident_adjustment import normalize_incident_adjustment_code
from acme_data.domains.quality.incident.adjustment.incident_exception import IncidentException
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveQuarantineSlotStatus(StrEnum):
    """Where a adaptive quarantine slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveQuarantineSlot:
    """A adaptive quarantine slot. Its code is unique within a tenant."""

    code: str
    title: str
    name: str
    channel: str
    summary: str
    amount: float
    floor_value: float
    locale: str
    attempts: int
    status: AdaptiveQuarantineSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveQuarantineSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveQuarantineSlotStatus) -> bool:
        match self.status:
            case AdaptiveQuarantineSlotStatus.REQUESTED:
                return next_ == AdaptiveQuarantineSlotStatus.REVOKED
            case AdaptiveQuarantineSlotStatus.GRANTED:
                return next_ == AdaptiveQuarantineSlotStatus.EXPIRED
            case AdaptiveQuarantineSlotStatus.REVOKED:
                return next_ == AdaptiveQuarantineSlotStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveQuarantineSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive quarantine slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_value(self) -> float:
        return round(self.floor_value * float(self.attempts), 2)

    def copy(self) -> AdaptiveQuarantineSlot:
        return AdaptiveQuarantineSlot(
            code=self.code,
            title=self.title,
            name=self.name,
            channel=self.channel,
            summary=self.summary,
            amount=self.amount,
            floor_value=self.floor_value,
            locale=self.locale,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_quarantine_slot(code: str, title: str) -> AdaptiveQuarantineSlot:
    """Starts a adaptive quarantine slot in status requested."""
    return AdaptiveQuarantineSlot(
        code=code,
        title=title,
        name="",
        channel="",
        summary="",
        amount=0.0,
        floor_value=0.0,
        locale="",
        attempts=0,
        status=AdaptiveQuarantineSlotStatus.REQUESTED,
    )


class AdaptiveQuarantineSlotRule(Protocol):
    """A rule a adaptive quarantine slot must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveQuarantineSlot) -> list[str]: ...


@dataclass
class AdaptiveQuarantineSlotRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveQuarantineSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQuarantineSlotTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveQuarantineSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQuarantineSlotAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: AdaptiveQuarantineSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is blocked"]
        return []


@dataclass
class AdaptiveQuarantineSlotAmountRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveQuarantineSlot) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveQuarantineSlotRequiredChannelRule:
    message: str

    def check(self, item: AdaptiveQuarantineSlot) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQuarantineSlotValidator:
    """Runs every rule of a adaptive quarantine slot."""

    rules: list[AdaptiveQuarantineSlotRule]

    def validate(self, item: AdaptiveQuarantineSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveQuarantineSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveQuarantineSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_quarantine_slot_validator() -> AdaptiveQuarantineSlotValidator:
    return AdaptiveQuarantineSlotValidator(
        rules=[AdaptiveQuarantineSlotRequiredCodeRule(message="adaptive quarantine slot needs this field"), AdaptiveQuarantineSlotTitleLengthRule(max_length=120), AdaptiveQuarantineSlotAllowedLocaleRule(allowed=[]), AdaptiveQuarantineSlotAmountRangeRule(min=2.2, max=2010.7), AdaptiveQuarantineSlotRequiredChannelRule(message="adaptive quarantine slot needs this field")],
    )


class AdaptiveQuarantineSlotStore(Protocol):
    """Keeps adaptive quarantine slots by code."""

    def find(self, code: str) -> AdaptiveQuarantineSlot | None: ...

    def save(self, item: AdaptiveQuarantineSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveQuarantineSlot]: ...


@dataclass
class MemoryAdaptiveQuarantineSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveQuarantineSlot]
    order: list[str]

    def find(self, code: str) -> AdaptiveQuarantineSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveQuarantineSlot) -> None:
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

    def list(self) -> list[AdaptiveQuarantineSlot]:
        out: list[AdaptiveQuarantineSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_quarantine_slot_store() -> AdaptiveQuarantineSlotStore:
    return MemoryAdaptiveQuarantineSlotStore(items={}, order=[])


@dataclass
class CachedAdaptiveQuarantineSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveQuarantineSlotStore
    entries: dict[str, AdaptiveQuarantineSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveQuarantineSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveQuarantineSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveQuarantineSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveQuarantineSlot]:
        return self.inner.list()


def new_cached_adaptive_quarantine_slot_store(
    inner: MemoryAdaptiveQuarantineSlotStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveQuarantineSlotStore:
    return CachedAdaptiveQuarantineSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveQuarantineSlotQuery:
    """Selects adaptive quarantine slots. Empty fields match all."""

    channel: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveQuarantineSlot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveQuarantineSlot]) -> list[AdaptiveQuarantineSlot]:
        matched: list[AdaptiveQuarantineSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_quarantine_slots(
    store: AdaptiveQuarantineSlotStore,
    query: AdaptiveQuarantineSlotQuery,
) -> list[AdaptiveQuarantineSlot]:
    return query.apply(store.list())


class AdaptiveQuarantineSlotStep(Protocol):
    """One step of the adaptive quarantine slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveQuarantineSlot, value: float) -> float: ...


@dataclass
class ChannelAdaptiveQuarantineSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: AdaptiveQuarantineSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveQuarantineSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveQuarantineSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveQuarantineSlotAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: AdaptiveQuarantineSlot, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class MinimumAdaptiveQuarantineSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveQuarantineSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveQuarantineSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveQuarantineSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAdaptiveQuarantineSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveQuarantineSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveQuarantineSlotEngine:
    """Runs the adaptive quarantine slot steps in order and keeps a trace of each."""

    steps: list[AdaptiveQuarantineSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveQuarantineSlot) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[AdaptiveQuarantineSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_quarantine_slot_engine(flags: Registry) -> AdaptiveQuarantineSlotEngine:
    return AdaptiveQuarantineSlotEngine(
        steps=[ChannelAdaptiveQuarantineSlotAdjuster(factors={"east": 0.97}), PercentAdaptiveQuarantineSlotAdjuster(percent=-17.3), AdaptiveQuarantineSlotAmountOffsetAdjuster(weight=0.46), MinimumAdaptiveQuarantineSlotAdjuster(minimum=1.8), TieredAdaptiveQuarantineSlotAdjuster(bounds=[1388.0, 1792.0, 5916.0, 6262.0], rates=[1.12, 1.08, 1.06, 0.96]), FlaggedAdaptiveQuarantineSlotAdjuster(flags=flags, flag="adaptive-quarantine-slot-default", percent=-7.4)],
        trace=[],
        floor=0.3,
        ceiling=14120.8,
    )


@dataclass
class AdaptiveQuarantineSlotCoordinator:
    """Moves adaptive quarantine slots through their life cycle and keeps a journal of what it did."""

    store: AdaptiveQuarantineSlotStore
    validator: AdaptiveQuarantineSlotValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveQuarantineSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive quarantine slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveQuarantineSlotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive quarantine slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveQuarantineSlotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive quarantine slot {code} not found")
        result = self.engine.evaluate(item)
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


def new_adaptive_quarantine_slot_coordinator(
    store: AdaptiveQuarantineSlotStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveQuarantineSlotCoordinator:
    return AdaptiveQuarantineSlotCoordinator(
        store=store,
        validator=default_adaptive_quarantine_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_quarantine_slot_engine(flags),
    )


def normalize_adaptive_quarantine_slot_code(code: str) -> str:
    """Puts a adaptive quarantine slot code in its canonical AQS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AQS-"):
        return clean
    return f"AQS-{clean.replace(' ', '-')}"


def probe_adaptive_quarantine_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-quarantine-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_incident_exceptions_for_slot(items: list[IncidentException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_adaptive_quarantine_slots_from_exception(items: list[IncidentException]) -> list[AdaptiveQuarantineSlot]:
    out: list[AdaptiveQuarantineSlot] = []
    for item in items:
        derived = new_adaptive_quarantine_slot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_adaptive_quarantine_slot(item: AdaptiveQuarantineSlot) -> str:
    return normalize_incident_adjustment_code(item.code)
