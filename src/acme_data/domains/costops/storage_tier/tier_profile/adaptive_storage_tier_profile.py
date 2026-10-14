"""Adaptive storage tier profiles: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveStorageTierProfileStatus(StrEnum):
    """Where a adaptive storage tier profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveStorageTierProfile:
    """A adaptive storage tier profile as the storage tier team keeps it."""

    code: str
    name: str
    reviewer: str
    capacity: int
    ceiling: float
    status: AdaptiveStorageTierProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveStorageTierProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveStorageTierProfileStatus) -> bool:
        match self.status:
            case AdaptiveStorageTierProfileStatus.CREATED:
                return next_ == AdaptiveStorageTierProfileStatus.RETIRED
            case AdaptiveStorageTierProfileStatus.VALIDATED:
                return next_ == AdaptiveStorageTierProfileStatus.PUBLISHED
            case AdaptiveStorageTierProfileStatus.PUBLISHED:
                match next_:
                    case AdaptiveStorageTierProfileStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveStorageTierProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive storage tier profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(self.ceiling - float(self.capacity), 2)

    def copy(self) -> AdaptiveStorageTierProfile:
        return AdaptiveStorageTierProfile(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            capacity=self.capacity,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_storage_tier_profile(code: str, name: str) -> AdaptiveStorageTierProfile:
    """Starts a adaptive storage tier profile in status created."""
    return AdaptiveStorageTierProfile(
        code=code,
        name=name,
        reviewer="",
        capacity=0,
        ceiling=0.0,
        status=AdaptiveStorageTierProfileStatus.CREATED,
    )


class AdaptiveStorageTierProfileRule(Protocol):
    """A rule a adaptive storage tier profile must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveStorageTierProfile) -> list[str]: ...


@dataclass
class AdaptiveStorageTierProfileCeilingRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveStorageTierProfile) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveStorageTierProfileCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveStorageTierProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveStorageTierProfileRequiredNameRule:
    message: str

    def check(self, item: AdaptiveStorageTierProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveStorageTierProfileCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveStorageTierProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveStorageTierProfileValidator:
    """Runs every rule of a adaptive storage tier profile."""

    rules: list[AdaptiveStorageTierProfileRule]

    def validate(self, item: AdaptiveStorageTierProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveStorageTierProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveStorageTierProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_storage_tier_profile_validator() -> AdaptiveStorageTierProfileValidator:
    return AdaptiveStorageTierProfileValidator(
        rules=[AdaptiveStorageTierProfileCeilingRangeRule(min=9.5, max=2159.6), AdaptiveStorageTierProfileCodePrefixRule(prefix="X"), AdaptiveStorageTierProfileRequiredNameRule(message="adaptive storage tier profile needs a value"), AdaptiveStorageTierProfileCodeLengthRule(max_length=120)],
    )


class AdaptiveStorageTierProfileStore(Protocol):
    """Keeps adaptive storage tier profiles by code."""

    def find(self, code: str) -> AdaptiveStorageTierProfile | None: ...

    def save(self, item: AdaptiveStorageTierProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveStorageTierProfile]: ...


@dataclass
class MemoryAdaptiveStorageTierProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveStorageTierProfile]
    order: list[str]

    def find(self, code: str) -> AdaptiveStorageTierProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveStorageTierProfile) -> None:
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

    def list(self) -> list[AdaptiveStorageTierProfile]:
        out: list[AdaptiveStorageTierProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_storage_tier_profile_store() -> AdaptiveStorageTierProfileStore:
    return MemoryAdaptiveStorageTierProfileStore(items={}, order=[])


@dataclass
class CachedAdaptiveStorageTierProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveStorageTierProfileStore
    entries: dict[str, AdaptiveStorageTierProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveStorageTierProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveStorageTierProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveStorageTierProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveStorageTierProfile]:
        return self.inner.list()


def new_cached_adaptive_storage_tier_profile_store(
    inner: MemoryAdaptiveStorageTierProfileStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveStorageTierProfileStore:
    return CachedAdaptiveStorageTierProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveStorageTierProfileQuery:
    """Selects adaptive storage tier profiles. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveStorageTierProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveStorageTierProfile]) -> list[AdaptiveStorageTierProfile]:
        matched: list[AdaptiveStorageTierProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_storage_tier_profiles(
    store: AdaptiveStorageTierProfileStore,
    query: AdaptiveStorageTierProfileQuery,
) -> list[AdaptiveStorageTierProfile]:
    return query.apply(store.list())


class AdaptiveStorageTierProfileFactor(Protocol):
    """One step of the adaptive storage tier profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveStorageTierProfile, value: float) -> float: ...


@dataclass
class RoundingAdaptiveStorageTierProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveStorageTierProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveStorageTierProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveStorageTierProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveStorageTierProfileCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: AdaptiveStorageTierProfile, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class NameAdaptiveStorageTierProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveStorageTierProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveStorageTierProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveStorageTierProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveStorageTierProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveStorageTierProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveStorageTierProfileEngine:
    """Runs the adaptive storage tier profile steps in order and keeps a trace of each."""

    steps: list[AdaptiveStorageTierProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveStorageTierProfile) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[AdaptiveStorageTierProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_storage_tier_profile_engine() -> AdaptiveStorageTierProfileEngine:
    return AdaptiveStorageTierProfileEngine(
        steps=[RoundingAdaptiveStorageTierProfileAdjuster(step=0.5), TieredAdaptiveStorageTierProfileAdjuster(bounds=[2897.0, 3594.0, 5722.0, 8144.0], rates=[0.88, 0.9, 1.05, 1.12]), AdaptiveStorageTierProfileCeilingOffsetAdjuster(weight=2.0), NameAdaptiveStorageTierProfileAdjuster(factors={"west": 1.31}), PercentAdaptiveStorageTierProfileAdjuster(percent=-21.7), CapAdaptiveStorageTierProfileAdjuster(cap=37849.0)],
        trace=[],
        floor=2.4,
        ceiling=13957.1,
    )


@dataclass
class AdaptiveStorageTierProfileView:
    """How screens and exports show a adaptive storage tier profile."""

    code_text: str
    name: str
    reviewer: str
    capacity_text: str
    ceiling: str
    status_label: str


def to_adaptive_storage_tier_profile_view(item: AdaptiveStorageTierProfile) -> AdaptiveStorageTierProfileView:
    return AdaptiveStorageTierProfileView(
        code_text=item.code,
        name=truncate(item.name, 120),
        reviewer=item.reviewer,
        capacity_text=str(item.capacity),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_storage_tier_profile_views(
    items: list[AdaptiveStorageTierProfile],
) -> list[AdaptiveStorageTierProfileView]:
    views: list[AdaptiveStorageTierProfileView] = []
    for item in items:
        views.append(to_adaptive_storage_tier_profile_view(item))
    return views


def sum_adaptive_storage_tier_profile_view(view: AdaptiveStorageTierProfileView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_capacity) + parsed_ceiling


@dataclass
class AdaptiveStorageTierProfileWorkflow:
    """Moves adaptive storage tier profiles through their life cycle and keeps a journal of what it did."""

    store: AdaptiveStorageTierProfileStore
    validator: AdaptiveStorageTierProfileValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveStorageTierProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive storage tier profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveStorageTierProfileStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive storage tier profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveStorageTierProfileStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive storage tier profile {code} not found")
        result = self.engine.price(item)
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


def new_adaptive_storage_tier_profile_workflow(
    store: AdaptiveStorageTierProfileStore,
    clock: Clock,
) -> AdaptiveStorageTierProfileWorkflow:
    return AdaptiveStorageTierProfileWorkflow(
        store=store,
        validator=default_adaptive_storage_tier_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_storage_tier_profile_engine(),
    )


def adaptive_storage_tier_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_adaptive_storage_tier_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-storage-tier-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_adaptive_storage_tier_profile_code(code: str) -> str:
    """Puts a adaptive storage tier profile code in its canonical ASTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASTP-"):
        return clean
    return f"ASTP-{clean.replace(' ', '-')}"


def adaptive_storage_tier_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
