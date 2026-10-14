"""Seasonal shadow records: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.deployment_draft.deployment_bundle import DeploymentBundle
from acme_data.domains.mlops.deployment.deployment_draft.deployment_reservation import deployment_reservation_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalShadowRecordStatus(StrEnum):
    """Where a seasonal shadow record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalShadowRecord:
    """A seasonal shadow record as the shadow team keeps it."""

    code: str
    label: str
    amount: float
    grace_days: int
    margin: float
    sequence: int
    column: str
    status: SeasonalShadowRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalShadowRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalShadowRecordStatus) -> bool:
        match self.status:
            case SeasonalShadowRecordStatus.PROPOSED:
                return next_ == SeasonalShadowRecordStatus.APPROVED
            case SeasonalShadowRecordStatus.APPROVED:
                match next_:
                    case SeasonalShadowRecordStatus.REJECTED | SeasonalShadowRecordStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalShadowRecordStatus.REJECTED:
                match next_:
                    case SeasonalShadowRecordStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalShadowRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal shadow record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.sequence) + float(self.grace_days), 2)

    def copy(self) -> SeasonalShadowRecord:
        return SeasonalShadowRecord(
            code=self.code,
            label=self.label,
            amount=self.amount,
            grace_days=self.grace_days,
            margin=self.margin,
            sequence=self.sequence,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_shadow_record(code: str, label: str) -> SeasonalShadowRecord:
    """Starts a seasonal shadow record in status proposed."""
    return SeasonalShadowRecord(
        code=code,
        label=label,
        amount=0.0,
        grace_days=0,
        margin=0.0,
        sequence=0,
        column="",
        status=SeasonalShadowRecordStatus.PROPOSED,
    )


class SeasonalShadowRecordRule(Protocol):
    """A rule a seasonal shadow record must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalShadowRecord) -> list[str]: ...


@dataclass
class SeasonalShadowRecordLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalShadowRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalShadowRecordRequiredCodeRule:
    message: str

    def check(self, item: SeasonalShadowRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalShadowRecordRequiredLabelRule:
    message: str

    def check(self, item: SeasonalShadowRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalShadowRecordValidator:
    """Runs every rule of a seasonal shadow record."""

    rules: list[SeasonalShadowRecordRule]

    def validate(self, item: SeasonalShadowRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalShadowRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalShadowRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_shadow_record_validator() -> SeasonalShadowRecordValidator:
    return SeasonalShadowRecordValidator(
        rules=[SeasonalShadowRecordLabelLengthRule(max_length=120), SeasonalShadowRecordRequiredCodeRule(message="seasonal shadow record needs a value"), SeasonalShadowRecordRequiredLabelRule(message="seasonal shadow record needs an entry")],
    )


class SeasonalShadowRecordStore(Protocol):
    """Keeps seasonal shadow records by code."""

    def find(self, code: str) -> SeasonalShadowRecord | None: ...

    def save(self, item: SeasonalShadowRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalShadowRecord]: ...


@dataclass
class MemorySeasonalShadowRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalShadowRecord]
    order: list[str]

    def find(self, code: str) -> SeasonalShadowRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalShadowRecord) -> None:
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

    def list(self) -> list[SeasonalShadowRecord]:
        out: list[SeasonalShadowRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_shadow_record_store() -> SeasonalShadowRecordStore:
    return MemorySeasonalShadowRecordStore(items={}, order=[])


@dataclass
class CachedSeasonalShadowRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalShadowRecordStore
    entries: dict[str, SeasonalShadowRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalShadowRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalShadowRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalShadowRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalShadowRecord]:
        return self.inner.list()


def new_cached_seasonal_shadow_record_store(
    inner: MemorySeasonalShadowRecordStore,
    ttl: int,
    clock: Clock,
) -> SeasonalShadowRecordStore:
    return CachedSeasonalShadowRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalShadowRecordQuery:
    """Selects seasonal shadow records. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalShadowRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalShadowRecord]) -> list[SeasonalShadowRecord]:
        matched: list[SeasonalShadowRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_shadow_records(
    store: SeasonalShadowRecordStore,
    query: SeasonalShadowRecordQuery,
) -> list[SeasonalShadowRecord]:
    return query.apply(store.list())


class SeasonalShadowRecordModifier(Protocol):
    """One step of the seasonal shadow record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalShadowRecord, value: float) -> float: ...


@dataclass
class RoundingSeasonalShadowRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalShadowRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedSeasonalShadowRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalShadowRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSeasonalShadowRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalShadowRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalShadowRecordGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: SeasonalShadowRecord, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class LabelSeasonalShadowRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalShadowRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSeasonalShadowRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalShadowRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalShadowRecordEngine:
    """Runs the seasonal shadow record steps in order and keeps a trace of each."""

    steps: list[SeasonalShadowRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalShadowRecord) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalShadowRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_shadow_record_engine(flags: Registry) -> SeasonalShadowRecordEngine:
    return SeasonalShadowRecordEngine(
        steps=[RoundingSeasonalShadowRecordAdjuster(step=5.0), FlaggedSeasonalShadowRecordAdjuster(flags=flags, flag="seasonal-shadow-record-pending", percent=6.1), PercentSeasonalShadowRecordAdjuster(percent=-10.6), SeasonalShadowRecordGraceDaysOffsetAdjuster(weight=1.07), LabelSeasonalShadowRecordAdjuster(factors={"south": 1.23, "central": 0.84}), TieredSeasonalShadowRecordAdjuster(bounds=[3120.0, 3200.0], rates=[0.84, 0.96])],
        trace=[],
        floor=3.3,
        ceiling=75957.5,
    )


@dataclass
class SeasonalShadowRecordDesk:
    """Moves seasonal shadow records through their life cycle and keeps a journal of what it did."""

    store: SeasonalShadowRecordStore
    validator: SeasonalShadowRecordValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalShadowRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal shadow record {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalShadowRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal shadow record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalShadowRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal shadow record {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_seasonal_shadow_record_desk(
    store: SeasonalShadowRecordStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalShadowRecordDesk:
    return SeasonalShadowRecordDesk(
        store=store,
        validator=default_seasonal_shadow_record_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_shadow_record_engine(flags),
    )


def merge_seasonal_shadow_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_shadow_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_shadow_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27178.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27178.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_deployment_bundles_for_record(items: list[DeploymentBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_seasonal_shadow_records_from_bundle(items: list[DeploymentBundle]) -> list[SeasonalShadowRecord]:
    out: list[SeasonalShadowRecord] = []
    for item in items:
        derived = new_seasonal_shadow_record(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_seasonal_shadow_record(item: SeasonalShadowRecord) -> float:
    return deployment_reservation_weight(8, True)
