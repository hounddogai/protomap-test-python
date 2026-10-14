"""Domain profiles: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DomainProfileStatus(StrEnum):
    """Where a domain profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DomainProfile:
    """One domain profile, with what the planners need to act on it."""

    code: str
    name: str
    revision: int
    score: float
    region: str
    timezone: str
    sequence: int
    status: DomainProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DomainProfileStatus) -> bool:
        match self.status:
            case DomainProfileStatus.IDLE:
                match next_:
                    case DomainProfileStatus.WARMING | DomainProfileStatus.STOPPED:
                        return True
                return False
            case DomainProfileStatus.WARMING:
                match next_:
                    case DomainProfileStatus.READY | DomainProfileStatus.STOPPED:
                        return True
                return False
            case DomainProfileStatus.READY:
                return next_ == DomainProfileStatus.DRAINING or next_ == DomainProfileStatus.STOPPED
            case DomainProfileStatus.DRAINING:
                match next_:
                    case DomainProfileStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(float(self.sequence) - float(self.revision), 2)

    def copy(self) -> DomainProfile:
        return DomainProfile(
            code=self.code,
            name=self.name,
            revision=self.revision,
            score=self.score,
            region=self.region,
            timezone=self.timezone,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_domain_profile(code: str, name: str) -> DomainProfile:
    """Starts a domain profile in status idle."""
    return DomainProfile(
        code=code,
        name=name,
        revision=0,
        score=0.0,
        region="",
        timezone="",
        sequence=0,
        status=DomainProfileStatus.IDLE,
    )


class DomainProfileRule(Protocol):
    """A rule a domain profile must pass. Check returns its problems, or none."""

    def check(self, item: DomainProfile) -> list[str]: ...


@dataclass
class DomainProfileSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DomainProfile) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class DomainProfileRequiredTimezoneRule:
    message: str

    def check(self, item: DomainProfile) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainProfileCodeLengthRule:
    max_length: int

    def check(self, item: DomainProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainProfileRequiredNameRule:
    message: str

    def check(self, item: DomainProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainProfileValidator:
    """Runs every rule of a domain profile."""

    rules: list[DomainProfileRule]

    def validate(self, item: DomainProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_profile_validator() -> DomainProfileValidator:
    return DomainProfileValidator(
        rules=[DomainProfileSequenceRangeRule(min=255, max=86400), DomainProfileRequiredTimezoneRule(message="domain profile needs a value"), DomainProfileCodeLengthRule(max_length=86400), DomainProfileRequiredNameRule(message="domain profile needs this field")],
    )


class DomainProfileStore(Protocol):
    """Keeps domain profiles by code."""

    def find(self, code: str) -> DomainProfile | None: ...

    def save(self, item: DomainProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainProfile]: ...


@dataclass
class MemoryDomainProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainProfile]
    order: list[str]

    def find(self, code: str) -> DomainProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainProfile) -> None:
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

    def list(self) -> list[DomainProfile]:
        out: list[DomainProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_profile_store() -> DomainProfileStore:
    return MemoryDomainProfileStore(items={}, order=[])


@dataclass
class CachedDomainProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainProfileStore
    entries: dict[str, DomainProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainProfile]:
        return self.inner.list()


def new_cached_domain_profile_store(inner: MemoryDomainProfileStore, ttl: int, clock: Clock) -> DomainProfileStore:
    return CachedDomainProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainProfileQuery:
    """Selects domain profiles. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainProfile) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainProfile]) -> list[DomainProfile]:
        matched: list[DomainProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_profiles(store: DomainProfileStore, query: DomainProfileQuery) -> list[DomainProfile]:
    return query.apply(store.list())


class DomainProfileModifier(Protocol):
    """One step of the domain profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainProfile, value: float) -> float: ...


@dataclass
class PercentDomainProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDomainProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDomainProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDomainProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DomainProfileEngine:
    """Runs the domain profile steps in order and keeps a trace of each."""

    steps: list[DomainProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DomainProfile) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[DomainProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_domain_profile_engine(flags: Registry) -> DomainProfileEngine:
    return DomainProfileEngine(
        steps=[PercentDomainProfileAdjuster(percent=10.6), CapDomainProfileAdjuster(cap=41800.0), TieredDomainProfileAdjuster(bounds=[5333.0, 7341.0, 8778.0, 8783.0], rates=[0.84, 1.05, 0.82, 0.81]), FlaggedDomainProfileAdjuster(flags=flags, flag="domain-profile-capped", percent=6.9)],
        trace=[],
        floor=3.3,
        ceiling=26572.0,
    )


@dataclass
class DomainProfileView:
    """How screens and exports show a domain profile."""

    code_text: str
    name: str
    revision: str
    score: str
    region: str
    timezone: str
    sequence: str
    status_label: str


def to_domain_profile_view(item: DomainProfile) -> DomainProfileView:
    return DomainProfileView(
        code_text=item.code,
        name=item.name,
        revision=str(item.revision),
        score=format(item.score, ".2f"),
        region=item.region,
        timezone=truncate(item.timezone, 120),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_domain_profile_views(items: list[DomainProfile]) -> list[DomainProfileView]:
    views: list[DomainProfileView] = []
    for item in items:
        views.append(to_domain_profile_view(item))
    return views


def sum_domain_profile_view(view: DomainProfileView) -> float:
    parsed_revision = int(view.revision)
    parsed_score = float(view.score)
    parsed_sequence = int(view.sequence)
    return float(parsed_revision) + parsed_score + float(parsed_sequence)


def domain_profile_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_domain_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_domain_profile_code(code: str) -> str:
    """Puts a domain profile code in its canonical DP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DP-"):
        return clean
    return f"DP-{clean.replace(' ', '-')}"


def classify_domain_profile(score: float) -> str:
    """Names the band a domain profile score falls in."""
    if score < 45.3:
        return "watch"
    if score < 73.8:
        return "low"
    if score < 81.5:
        return "critical"
    return "medium"
