"""Incident digests: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.set_slot.strict_rule_set_slot import (
    StrictRuleSetSlot,
    strict_rule_set_slot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class IncidentDigestStatus(StrEnum):
    """Where a incident digest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IncidentDigest:
    """A incident digest. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    job_id: str
    drift: float
    tags: list[str]
    capacity: int
    unit: str
    status: IncidentDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentDigestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentDigestStatus) -> bool:
        match self.status:
            case IncidentDigestStatus.CREATED:
                return next_ == IncidentDigestStatus.VALIDATED or next_ == IncidentDigestStatus.RETIRED
            case IncidentDigestStatus.VALIDATED:
                return next_ == IncidentDigestStatus.PUBLISHED or next_ == IncidentDigestStatus.RETIRED
            case IncidentDigestStatus.PUBLISHED:
                return next_ == IncidentDigestStatus.RETIRED
        return False

    def move_to(self, next_: IncidentDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.drift - float(self.capacity), 2)

    def copy(self) -> IncidentDigest:
        return IncidentDigest(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            job_id=self.job_id,
            drift=self.drift,
            tags=self.tags,
            capacity=self.capacity,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_incident_digest(code: str, name: str) -> IncidentDigest:
    """Starts a incident digest in status created."""
    return IncidentDigest(
        code=code,
        name=name,
        window_days=0,
        job_id="",
        drift=0.0,
        tags=[],
        capacity=0,
        unit="",
        status=IncidentDigestStatus.CREATED,
    )


class IncidentDigestRule(Protocol):
    """A rule a incident digest must pass. Check returns its problems, or none."""

    def check(self, item: IncidentDigest) -> list[str]: ...


@dataclass
class IncidentDigestNameLengthRule:
    max_length: int

    def check(self, item: IncidentDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentDigestRequiredJobIdRule:
    message: str

    def check(self, item: IncidentDigest) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentDigestWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: IncidentDigest) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class IncidentDigestCodePrefixRule:
    prefix: str

    def check(self, item: IncidentDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentDigestCapacityRangeRule:
    min: int
    max: int

    def check(self, item: IncidentDigest) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class IncidentDigestRequiredUnitRule:
    message: str

    def check(self, item: IncidentDigest) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentDigestValidator:
    """Runs every rule of a incident digest."""

    rules: list[IncidentDigestRule]

    def validate(self, item: IncidentDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_digest_validator() -> IncidentDigestValidator:
    return IncidentDigestValidator(
        rules=[IncidentDigestNameLengthRule(max_length=16), IncidentDigestRequiredJobIdRule(message="incident digest needs an entry"), IncidentDigestWindowDaysRangeRule(min=32, max=1000), IncidentDigestCodePrefixRule(prefix="X"), IncidentDigestCapacityRangeRule(min=32, max=64), IncidentDigestRequiredUnitRule(message="incident digest needs this field")],
    )


class IncidentDigestStore(Protocol):
    """Keeps incident digests by code."""

    def find(self, code: str) -> IncidentDigest | None: ...

    def save(self, item: IncidentDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentDigest]: ...


@dataclass
class MemoryIncidentDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentDigest]
    order: list[str]

    def find(self, code: str) -> IncidentDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentDigest) -> None:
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

    def list(self) -> list[IncidentDigest]:
        out: list[IncidentDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_digest_store() -> IncidentDigestStore:
    return MemoryIncidentDigestStore(items={}, order=[])


@dataclass
class CachedIncidentDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentDigestStore
    entries: dict[str, IncidentDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentDigest]:
        return self.inner.list()


def new_cached_incident_digest_store(
    inner: MemoryIncidentDigestStore,
    ttl: int,
    clock: Clock,
) -> IncidentDigestStore:
    return CachedIncidentDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentDigestQuery:
    """Selects incident digests. Empty fields match all."""

    unit: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentDigest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentDigest]) -> list[IncidentDigest]:
        matched: list[IncidentDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_digests(store: IncidentDigestStore, query: IncidentDigestQuery) -> list[IncidentDigest]:
    return query.apply(store.list())


class IncidentDigestStep(Protocol):
    """One step of the incident digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentDigest, value: float) -> float: ...


@dataclass
class FlaggedIncidentDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentIncidentDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentDigestCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: IncidentDigest, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class MinimumIncidentDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredIncidentDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IncidentDigestEngine:
    """Runs the incident digest steps in order and keeps a trace of each."""

    steps: list[IncidentDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentDigest) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_digest_engine(flags: Registry) -> IncidentDigestEngine:
    return IncidentDigestEngine(
        steps=[FlaggedIncidentDigestAdjuster(flags=flags, flag="incident-digest-tiered", percent=0.9), PercentIncidentDigestAdjuster(percent=9.0), IncidentDigestCapacityOffsetAdjuster(weight=0.32), MinimumIncidentDigestAdjuster(minimum=4.6), TieredIncidentDigestAdjuster(bounds=[3049.0, 3315.0, 9444.0], rates=[1.05, 0.95, 0.95])],
        trace=[],
        floor=0.3,
        ceiling=1756.2,
    )


@dataclass
class IncidentDigestView:
    """How screens and exports show a incident digest."""

    code: str
    name: str
    window_days: str
    job_id_text: str
    drift: str
    capacity: str
    unit: str
    status_label: str


def to_incident_digest_view(item: IncidentDigest) -> IncidentDigestView:
    return IncidentDigestView(
        code=truncate(item.code, 120),
        name=item.name,
        window_days=str(item.window_days),
        job_id_text=item.job_id,
        drift=format(item.drift, ".2f"),
        capacity=str(item.capacity),
        unit=truncate(item.unit, 40),
        status_label=f"{item.status}".upper(),
    )


def to_incident_digest_views(items: list[IncidentDigest]) -> list[IncidentDigestView]:
    views: list[IncidentDigestView] = []
    for item in items:
        views.append(to_incident_digest_view(item))
    return views


def sum_incident_digest_view(view: IncidentDigestView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_drift = float(view.drift)
    parsed_capacity = int(view.capacity)
    return float(parsed_window_days) + parsed_drift + float(parsed_capacity)


@dataclass
class IncidentDigestDesk:
    """Moves incident digests through their life cycle and keeps a journal of what it did."""

    store: IncidentDigestStore
    validator: IncidentDigestValidator
    clock: Clock
    journal: list[str]
    engine: IncidentDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentDigestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentDigestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident digest {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_incident_digest_desk(store: IncidentDigestStore, clock: Clock, flags: Registry) -> IncidentDigestDesk:
    return IncidentDigestDesk(
        store=store,
        validator=default_incident_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_digest_engine(flags),
    )


def classify_incident_digest(score: float) -> str:
    """Names the band a incident digest score falls in."""
    if score < 4.2:
        return "watch"
    if score < 18.9:
        return "minimal"
    if score < 49.4:
        return "critical"
    return "elevated"


def normalize_incident_digest_code(code: str) -> str:
    """Puts a incident digest code in its canonical ID- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ID-"):
        return clean
    return f"ID-{clean.replace(' ', '-')}"


def summarize_strict_rule_set_slots_for_digest(items: list[StrictRuleSetSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_incident_digests_from_slot(items: list[StrictRuleSetSlot]) -> list[IncidentDigest]:
    out: list[IncidentDigest] = []
    for item in items:
        derived = new_incident_digest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_incident_digest(item: IncidentDigest) -> float:
    return strict_rule_set_slot_weight(9, True)
