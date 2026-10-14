"""Audit profiles: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditProfileStatus(StrEnum):
    """Where a audit profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AuditProfile:
    """The record of a audit profile and its current status."""

    code: str
    label: str
    archived: bool
    priority: int
    bytes_scanned: int
    cost: float
    maximum: float
    feature_name: str
    title: str
    starts_at: int
    accuracy: float
    status: AuditProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AuditProfileStatus) -> bool:
        match self.status:
            case AuditProfileStatus.IDLE:
                return next_ == AuditProfileStatus.WARMING
            case AuditProfileStatus.WARMING:
                match next_:
                    case AuditProfileStatus.STOPPED:
                        return True
                return False
            case AuditProfileStatus.READY:
                return next_ == AuditProfileStatus.DRAINING
            case AuditProfileStatus.DRAINING:
                match next_:
                    case AuditProfileStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'audit profile'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.maximum * float(self.starts_at), 2)

    def copy(self) -> AuditProfile:
        return AuditProfile(
            code=self.code,
            label=self.label,
            archived=self.archived,
            priority=self.priority,
            bytes_scanned=self.bytes_scanned,
            cost=self.cost,
            maximum=self.maximum,
            feature_name=self.feature_name,
            title=self.title,
            starts_at=self.starts_at,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_audit_profile(code: str, label: str) -> AuditProfile:
    """Starts a audit profile in status idle."""
    return AuditProfile(
        code=code,
        label=label,
        archived=False,
        priority=0,
        bytes_scanned=0,
        cost=0.0,
        maximum=0.0,
        feature_name="",
        title="",
        starts_at=0,
        accuracy=0.0,
        status=AuditProfileStatus.IDLE,
    )


class AuditProfileRule(Protocol):
    """A rule a audit profile must pass. Check returns its problems, or none."""

    def check(self, item: AuditProfile) -> list[str]: ...


@dataclass
class AuditProfileAllowedTitleRule:
    allowed: list[str]

    def check(self, item: AuditProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class AuditProfileTitleLengthRule:
    max_length: int

    def check(self, item: AuditProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditProfileRequiredFeatureNameRule:
    message: str

    def check(self, item: AuditProfile) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditProfileRequiredLabelRule:
    message: str

    def check(self, item: AuditProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditProfileLabelLengthRule:
    max_length: int

    def check(self, item: AuditProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditProfileMaximumRangeRule:
    min: float
    max: float

    def check(self, item: AuditProfile) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditProfileValidator:
    """Runs every rule of a audit profile."""

    rules: list[AuditProfileRule]

    def validate(self, item: AuditProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_profile_validator() -> AuditProfileValidator:
    return AuditProfileValidator(
        rules=[AuditProfileAllowedTitleRule(allowed=[]), AuditProfileTitleLengthRule(max_length=32), AuditProfileRequiredFeatureNameRule(message="audit profile needs a value"), AuditProfileRequiredLabelRule(message="audit profile needs an entry"), AuditProfileLabelLengthRule(max_length=80), AuditProfileMaximumRangeRule(min=2.2, max=223.0)],
    )


class AuditProfileStore(Protocol):
    """Keeps audit profiles by code."""

    def find(self, code: str) -> AuditProfile | None: ...

    def save(self, item: AuditProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditProfile]: ...


@dataclass
class MemoryAuditProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditProfile]
    order: list[str]

    def find(self, code: str) -> AuditProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditProfile) -> None:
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

    def list(self) -> list[AuditProfile]:
        out: list[AuditProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_profile_store() -> AuditProfileStore:
    return MemoryAuditProfileStore(items={}, order=[])


@dataclass
class CachedAuditProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditProfileStore
    entries: dict[str, AuditProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditProfile]:
        return self.inner.list()


def new_cached_audit_profile_store(inner: MemoryAuditProfileStore, ttl: int, clock: Clock) -> AuditProfileStore:
    return CachedAuditProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditProfileQuery:
    """Selects audit profiles. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditProfile]) -> list[AuditProfile]:
        matched: list[AuditProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_profiles(store: AuditProfileStore, query: AuditProfileQuery) -> list[AuditProfile]:
    return query.apply(store.list())


class AuditProfileAdjuster(Protocol):
    """One step of the audit profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditProfile, value: float) -> float: ...


@dataclass
class FlaggedAuditProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAuditProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAuditProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AuditProfilePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: AuditProfile, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PercentAuditProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AuditProfileEngine:
    """Runs the audit profile steps in order and keeps a trace of each."""

    steps: list[AuditProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AuditProfile) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[AuditProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_audit_profile_engine(flags: Registry) -> AuditProfileEngine:
    return AuditProfileEngine(
        steps=[FlaggedAuditProfileAdjuster(flags=flags, flag="audit-profile-capped", percent=-6.2), RoundingAuditProfileAdjuster(step=0.5), TieredAuditProfileAdjuster(bounds=[1911.0, 2922.0, 5082.0], rates=[0.96, 0.89, 0.99]), AuditProfilePriorityOffsetAdjuster(weight=1.33), PercentAuditProfileAdjuster(percent=-16.2)],
        trace=[],
        floor=2.6,
        ceiling=50927.6,
    )


@dataclass
class AuditProfileReport:
    """Totals of audit profiles by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_audit_profile_report(title: str, items: list[AuditProfile], clock: Clock) -> AuditProfileReport:
    groups: dict[str, list[AuditProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AuditProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return AuditProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def audit_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_audit_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_audit_profile(score: float) -> str:
    """Names the band a audit profile score falls in."""
    if score < 74.2:
        return "minimal"
    if score < 91.6:
        return "elevated"
    return "ok"


def audit_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60027.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60027.0:
            break
        spent += amount
        accepted += 1
    return accepted
