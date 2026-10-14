"""Tiered incident manifests: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.incident_exception.scheduled_incident_exception import (
    ScheduledIncidentException,
    classify_scheduled_incident_exception,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredIncidentManifestStatus(StrEnum):
    """Where a tiered incident manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredIncidentManifest:
    """A tiered incident manifest as the incident team keeps it."""

    code: str
    title: str
    freshness_hours: int
    approved: bool
    capacity: int
    checksum: str
    visible: bool
    unit: str
    archived: bool
    status: TieredIncidentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredIncidentManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredIncidentManifestStatus) -> bool:
        match self.status:
            case TieredIncidentManifestStatus.REQUESTED:
                match next_:
                    case TieredIncidentManifestStatus.GRANTED | TieredIncidentManifestStatus.REVOKED:
                        return True
                return False
            case TieredIncidentManifestStatus.GRANTED:
                return next_ == TieredIncidentManifestStatus.REVOKED or next_ == TieredIncidentManifestStatus.EXPIRED
            case TieredIncidentManifestStatus.REVOKED:
                return next_ == TieredIncidentManifestStatus.EXPIRED
        return False

    def move_to(self, next_: TieredIncidentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered incident manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_total(self) -> float:
        return round(float(self.freshness_hours) * float(self.capacity), 2)

    def copy(self) -> TieredIncidentManifest:
        return TieredIncidentManifest(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            capacity=self.capacity,
            checksum=self.checksum,
            visible=self.visible,
            unit=self.unit,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_incident_manifest(code: str, title: str) -> TieredIncidentManifest:
    """Starts a tiered incident manifest in status requested."""
    return TieredIncidentManifest(
        code=code,
        title=title,
        freshness_hours=0,
        approved=False,
        capacity=0,
        checksum="",
        visible=False,
        unit="",
        archived=False,
        status=TieredIncidentManifestStatus.REQUESTED,
    )


class TieredIncidentManifestRule(Protocol):
    """A rule a tiered incident manifest must pass. Check returns its problems, or none."""

    def check(self, item: TieredIncidentManifest) -> list[str]: ...


@dataclass
class TieredIncidentManifestFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: TieredIncidentManifest) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class TieredIncidentManifestCapacityRangeRule:
    min: int
    max: int

    def check(self, item: TieredIncidentManifest) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredIncidentManifestUnitLengthRule:
    max_length: int

    def check(self, item: TieredIncidentManifest) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredIncidentManifestApprovedGuardRule:
    limit: int

    def check(self, item: TieredIncidentManifest) -> list[str]:
        if item.approved and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while approved"]
        return []


@dataclass
class TieredIncidentManifestCodeLengthRule:
    max_length: int

    def check(self, item: TieredIncidentManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredIncidentManifestValidator:
    """Runs every rule of a tiered incident manifest."""

    rules: list[TieredIncidentManifestRule]

    def validate(self, item: TieredIncidentManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredIncidentManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredIncidentManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_incident_manifest_validator() -> TieredIncidentManifestValidator:
    return TieredIncidentManifestValidator(
        rules=[TieredIncidentManifestFreshnessHoursRangeRule(min=86400, max=86400), TieredIncidentManifestCapacityRangeRule(min=64, max=86400), TieredIncidentManifestUnitLengthRule(max_length=1000), TieredIncidentManifestApprovedGuardRule(limit=86400), TieredIncidentManifestCodeLengthRule(max_length=64)],
    )


class TieredIncidentManifestStore(Protocol):
    """Keeps tiered incident manifests by code."""

    def find(self, code: str) -> TieredIncidentManifest | None: ...

    def save(self, item: TieredIncidentManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredIncidentManifest]: ...


@dataclass
class MemoryTieredIncidentManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredIncidentManifest]
    order: list[str]

    def find(self, code: str) -> TieredIncidentManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredIncidentManifest) -> None:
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

    def list(self) -> list[TieredIncidentManifest]:
        out: list[TieredIncidentManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_incident_manifest_store() -> TieredIncidentManifestStore:
    return MemoryTieredIncidentManifestStore(items={}, order=[])


@dataclass
class CachedTieredIncidentManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredIncidentManifestStore
    entries: dict[str, TieredIncidentManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredIncidentManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredIncidentManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredIncidentManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredIncidentManifest]:
        return self.inner.list()


def new_cached_tiered_incident_manifest_store(
    inner: MemoryTieredIncidentManifestStore,
    ttl: int,
    clock: Clock,
) -> TieredIncidentManifestStore:
    return CachedTieredIncidentManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredIncidentManifestQuery:
    """Selects tiered incident manifests. Empty fields match all."""

    unit: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredIncidentManifest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredIncidentManifest]) -> list[TieredIncidentManifest]:
        matched: list[TieredIncidentManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_incident_manifests(
    store: TieredIncidentManifestStore,
    query: TieredIncidentManifestQuery,
) -> list[TieredIncidentManifest]:
    return query.apply(store.list())


class TieredIncidentManifestModifier(Protocol):
    """One step of the tiered incident manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredIncidentManifest, value: float) -> float: ...


@dataclass
class FlaggedTieredIncidentManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredIncidentManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredIncidentManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredIncidentManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTieredIncidentManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredIncidentManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredIncidentManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredIncidentManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIncidentManifestEngine:
    """Runs the tiered incident manifest steps in order and keeps a trace of each."""

    steps: list[TieredIncidentManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredIncidentManifest) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredIncidentManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_incident_manifest_engine(flags: Registry) -> TieredIncidentManifestEngine:
    return TieredIncidentManifestEngine(
        steps=[FlaggedTieredIncidentManifestAdjuster(flags=flags, flag="tiered-incident-manifest-global", percent=-7.5), CapTieredIncidentManifestAdjuster(cap=19115.0), RoundingTieredIncidentManifestAdjuster(step=0.25), PercentTieredIncidentManifestAdjuster(percent=18.1)],
        trace=[],
        floor=1.8,
        ceiling=90272.1,
    )


@dataclass
class TieredIncidentManifestView:
    """How screens and exports show a tiered incident manifest."""

    code_text: str
    title: str
    freshness_hours_text: str
    approved: str
    capacity: str
    checksum_text: str
    visible: str
    unit: str
    archived_text: str
    status_label: str


def to_tiered_incident_manifest_view(item: TieredIncidentManifest) -> TieredIncidentManifestView:
    return TieredIncidentManifestView(
        code_text=item.code,
        title=item.title,
        freshness_hours_text=str(item.freshness_hours),
        approved=f"{item.approved}",
        capacity=str(item.capacity),
        checksum_text=item.checksum,
        visible=f"{item.visible}",
        unit=item.unit,
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_tiered_incident_manifest_views(items: list[TieredIncidentManifest]) -> list[TieredIncidentManifestView]:
    views: list[TieredIncidentManifestView] = []
    for item in items:
        views.append(to_tiered_incident_manifest_view(item))
    return views


def sum_tiered_incident_manifest_view(view: TieredIncidentManifestView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_capacity = int(view.capacity)
    return float(parsed_freshness_hours) + float(parsed_capacity)


@dataclass
class TieredIncidentManifestManager:
    """Moves tiered incident manifests through their life cycle and keeps a journal of what it did."""

    store: TieredIncidentManifestStore
    validator: TieredIncidentManifestValidator
    clock: Clock
    journal: list[str]
    engine: TieredIncidentManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered incident manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredIncidentManifestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered incident manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredIncidentManifestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered incident manifest {code} not found")
        result = self.engine.evaluate(item)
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


def new_tiered_incident_manifest_manager(
    store: TieredIncidentManifestStore,
    clock: Clock,
    flags: Registry,
) -> TieredIncidentManifestManager:
    return TieredIncidentManifestManager(
        store=store,
        validator=default_tiered_incident_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_incident_manifest_engine(flags),
    )


def merge_tiered_incident_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_tiered_incident_manifest(score: float) -> str:
    """Names the band a tiered incident manifest score falls in."""
    if score < 14.7:
        return "watch"
    if score < 32.0:
        return "low"
    return "minimal"


def probe_tiered_incident_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-incident-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_tiered_incident_manifest_code(code: str) -> str:
    """Puts a tiered incident manifest code in its canonical TIM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TIM-"):
        return clean
    return f"TIM-{clean.replace(' ', '-')}"


def summarize_scheduled_incident_exceptions_for_manifest(
    items: list[ScheduledIncidentException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_tiered_incident_manifests_from_exception(
    items: list[ScheduledIncidentException],
) -> list[TieredIncidentManifest]:
    out: list[TieredIncidentManifest] = []
    for item in items:
        derived = new_tiered_incident_manifest(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_tiered_incident_manifest(item: TieredIncidentManifest) -> str:
    return classify_scheduled_incident_exception(item.projected_total())
