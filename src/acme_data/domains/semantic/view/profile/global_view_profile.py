"""Global view profiles: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class GlobalViewProfileStatus(StrEnum):
    """Where a global view profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalViewProfile:
    """The record of a global view profile and its current status."""

    code: str
    label: str
    weight: float
    currency: str
    watermark: int
    attributes: dict[str, str]
    attempts: int
    checksum: str
    external_ref: str
    owner_team: str
    status: GlobalViewProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalViewProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalViewProfileStatus) -> bool:
        match self.status:
            case GlobalViewProfileStatus.DRAFT:
                match next_:
                    case GlobalViewProfileStatus.PENDING | GlobalViewProfileStatus.ACTIVE:
                        return True
                return False
            case GlobalViewProfileStatus.PENDING:
                return next_ == GlobalViewProfileStatus.ACTIVE or next_ == GlobalViewProfileStatus.CLOSED
            case GlobalViewProfileStatus.ACTIVE:
                match next_:
                    case GlobalViewProfileStatus.SUSPENDED | GlobalViewProfileStatus.CLOSED:
                        return True
                return False
            case GlobalViewProfileStatus.SUSPENDED:
                return next_ == GlobalViewProfileStatus.CLOSED
        return False

    def move_to(self, next_: GlobalViewProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global view profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.attempts) - self.weight, 2)

    def copy(self) -> GlobalViewProfile:
        return GlobalViewProfile(
            code=self.code,
            label=self.label,
            weight=self.weight,
            currency=self.currency,
            watermark=self.watermark,
            attributes=self.attributes,
            attempts=self.attempts,
            checksum=self.checksum,
            external_ref=self.external_ref,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_view_profile(code: str, label: str) -> GlobalViewProfile:
    """Starts a global view profile in status draft."""
    return GlobalViewProfile(
        code=code,
        label=label,
        weight=0.0,
        currency="",
        watermark=0,
        attributes={},
        attempts=0,
        checksum="",
        external_ref="",
        owner_team="",
        status=GlobalViewProfileStatus.DRAFT,
    )


class GlobalViewProfileRule(Protocol):
    """A rule a global view profile must pass. Check returns its problems, or none."""

    def check(self, item: GlobalViewProfile) -> list[str]: ...


@dataclass
class GlobalViewProfileRequiredChecksumRule:
    message: str

    def check(self, item: GlobalViewProfile) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalViewProfileWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: GlobalViewProfile) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalViewProfileCodePrefixRule:
    prefix: str

    def check(self, item: GlobalViewProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalViewProfileAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: GlobalViewProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is inconsistent"]
        return []


@dataclass
class GlobalViewProfileValidator:
    """Runs every rule of a global view profile."""

    rules: list[GlobalViewProfileRule]

    def validate(self, item: GlobalViewProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalViewProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalViewProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_view_profile_validator() -> GlobalViewProfileValidator:
    return GlobalViewProfileValidator(
        rules=[GlobalViewProfileRequiredChecksumRule(message="global view profile needs a value"), GlobalViewProfileWatermarkRangeRule(min=32, max=255), GlobalViewProfileCodePrefixRule(prefix="ACM"), GlobalViewProfileAllowedChecksumRule(allowed=["weighted", "legacy"])],
    )


class GlobalViewProfileStore(Protocol):
    """Keeps global view profiles by code."""

    def find(self, code: str) -> GlobalViewProfile | None: ...

    def save(self, item: GlobalViewProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalViewProfile]: ...


@dataclass
class MemoryGlobalViewProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalViewProfile]
    order: list[str]

    def find(self, code: str) -> GlobalViewProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalViewProfile) -> None:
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

    def list(self) -> list[GlobalViewProfile]:
        out: list[GlobalViewProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_view_profile_store() -> GlobalViewProfileStore:
    return MemoryGlobalViewProfileStore(items={}, order=[])


@dataclass
class CachedGlobalViewProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalViewProfileStore
    entries: dict[str, GlobalViewProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalViewProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalViewProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalViewProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalViewProfile]:
        return self.inner.list()


def new_cached_global_view_profile_store(
    inner: MemoryGlobalViewProfileStore,
    ttl: int,
    clock: Clock,
) -> GlobalViewProfileStore:
    return CachedGlobalViewProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalViewProfileQuery:
    """Selects global view profiles. Empty fields match all."""

    owner_team: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalViewProfile) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalViewProfile]) -> list[GlobalViewProfile]:
        matched: list[GlobalViewProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_view_profiles(
    store: GlobalViewProfileStore,
    query: GlobalViewProfileQuery,
) -> list[GlobalViewProfile]:
    return query.apply(store.list())


class GlobalViewProfileFactor(Protocol):
    """One step of the global view profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalViewProfile, value: float) -> float: ...


@dataclass
class TieredGlobalViewProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalViewProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalViewProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalViewProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalViewProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalViewProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamGlobalViewProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: GlobalViewProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalViewProfileEngine:
    """Runs the global view profile steps in order and keeps a trace of each."""

    steps: list[GlobalViewProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalViewProfile) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalViewProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_view_profile_engine() -> GlobalViewProfileEngine:
    return GlobalViewProfileEngine(
        steps=[TieredGlobalViewProfileAdjuster(bounds=[1319.0, 1638.0, 6989.0], rates=[1.04, 1.06, 1.12]), MinimumGlobalViewProfileAdjuster(minimum=48.6), CapGlobalViewProfileAdjuster(cap=1381.0), OwnerTeamGlobalViewProfileAdjuster(factors={"north": 1.17})],
        trace=[],
        floor=0.9,
        ceiling=83363.0,
    )


def global_view_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_global_view_profile_code(code: str) -> str:
    """Puts a global view profile code in its canonical GVP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GVP-"):
        return clean
    return f"GVP-{clean.replace(' ', '-')}"
