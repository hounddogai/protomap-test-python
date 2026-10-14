"""Profile audits: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.rollup.incident_rollup import IncidentRollup, incident_rollup_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ProfileAuditStatus(StrEnum):
    """Where a profile audit is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileAudit:
    """The record of a profile audit and its current status."""

    code: str
    title: str
    revision: int
    bytes_scanned: int
    attempts: int
    cost: float
    freshness_hours: int
    ceiling: float
    weight: float
    version: int
    status: ProfileAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileAuditStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileAuditStatus) -> bool:
        match self.status:
            case ProfileAuditStatus.NEW:
                match next_:
                    case ProfileAuditStatus.DONE | ProfileAuditStatus.FAILED:
                        return True
                return False
            case ProfileAuditStatus.QUEUED:
                match next_:
                    case ProfileAuditStatus.RUNNING | ProfileAuditStatus.DONE:
                        return True
                return False
            case ProfileAuditStatus.RUNNING:
                return next_ == ProfileAuditStatus.FAILED
            case ProfileAuditStatus.DONE:
                return next_ == ProfileAuditStatus.FAILED
        return False

    def move_to(self, next_: ProfileAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_volume(self) -> float:
        return round(self.cost - float(self.bytes_scanned), 2)

    def copy(self) -> ProfileAudit:
        return ProfileAudit(
            code=self.code,
            title=self.title,
            revision=self.revision,
            bytes_scanned=self.bytes_scanned,
            attempts=self.attempts,
            cost=self.cost,
            freshness_hours=self.freshness_hours,
            ceiling=self.ceiling,
            weight=self.weight,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_audit(code: str, title: str) -> ProfileAudit:
    """Starts a profile audit in status new."""
    return ProfileAudit(
        code=code,
        title=title,
        revision=0,
        bytes_scanned=0,
        attempts=0,
        cost=0.0,
        freshness_hours=0,
        ceiling=0.0,
        weight=0.0,
        version=0,
        status=ProfileAuditStatus.NEW,
    )


class ProfileAuditRule(Protocol):
    """A rule a profile audit must pass. Check returns its problems, or none."""

    def check(self, item: ProfileAudit) -> list[str]: ...


@dataclass
class ProfileAuditRequiredCodeRule:
    message: str

    def check(self, item: ProfileAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileAuditBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ProfileAudit) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileAuditRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ProfileAudit) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ProfileAuditTitleLengthRule:
    max_length: int

    def check(self, item: ProfileAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileAuditRequiredTitleRule:
    message: str

    def check(self, item: ProfileAudit) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileAuditCodeLengthRule:
    max_length: int

    def check(self, item: ProfileAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileAuditValidator:
    """Runs every rule of a profile audit."""

    rules: list[ProfileAuditRule]

    def validate(self, item: ProfileAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_audit_validator() -> ProfileAuditValidator:
    return ProfileAuditValidator(
        rules=[ProfileAuditRequiredCodeRule(message="profile audit needs an entry"), ProfileAuditBytesScannedRangeRule(min=64, max=86400), ProfileAuditRevisionRangeRule(min=80, max=255), ProfileAuditTitleLengthRule(max_length=1000), ProfileAuditRequiredTitleRule(message="profile audit needs this field"), ProfileAuditCodeLengthRule(max_length=64)],
    )


class ProfileAuditStore(Protocol):
    """Keeps profile audits by code."""

    def find(self, code: str) -> ProfileAudit | None: ...

    def save(self, item: ProfileAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileAudit]: ...


@dataclass
class MemoryProfileAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileAudit]
    order: list[str]

    def find(self, code: str) -> ProfileAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileAudit) -> None:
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

    def list(self) -> list[ProfileAudit]:
        out: list[ProfileAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_audit_store() -> ProfileAuditStore:
    return MemoryProfileAuditStore(items={}, order=[])


@dataclass
class CachedProfileAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileAuditStore
    entries: dict[str, ProfileAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileAudit]:
        return self.inner.list()


def new_cached_profile_audit_store(inner: MemoryProfileAuditStore, ttl: int, clock: Clock) -> ProfileAuditStore:
    return CachedProfileAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileAuditQuery:
    """Selects profile audits. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileAudit]) -> list[ProfileAudit]:
        matched: list[ProfileAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_audits(store: ProfileAuditStore, query: ProfileAuditQuery) -> list[ProfileAudit]:
    return query.apply(store.list())


class ProfileAuditModifier(Protocol):
    """One step of the profile audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileAudit, value: float) -> float: ...


@dataclass
class RoundingProfileAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumProfileAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredProfileAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ProfileAuditCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: ProfileAudit, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class ProfileAuditEngine:
    """Runs the profile audit steps in order and keeps a trace of each."""

    steps: list[ProfileAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ProfileAudit) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_profile_audit_engine() -> ProfileAuditEngine:
    return ProfileAuditEngine(
        steps=[RoundingProfileAuditAdjuster(step=0.5), MinimumProfileAuditAdjuster(minimum=35.6), TieredProfileAuditAdjuster(bounds=[6585.0, 9958.0], rates=[0.87, 1.04]), ProfileAuditCeilingOffsetAdjuster(weight=1.52)],
        trace=[],
        floor=0.5,
        ceiling=67566.4,
    )


@dataclass
class ProfileAuditView:
    """How screens and exports show a profile audit."""

    code_text: str
    title: str
    revision: str
    bytes_scanned_text: str
    attempts: str
    cost: str
    freshness_hours_text: str
    ceiling: str
    weight_text: str
    version_text: str
    status_label: str


def to_profile_audit_view(item: ProfileAudit) -> ProfileAuditView:
    return ProfileAuditView(
        code_text=truncate(item.code, 40),
        title=item.title,
        revision=str(item.revision),
        bytes_scanned_text=str(item.bytes_scanned),
        attempts=str(item.attempts),
        cost=format(item.cost, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        ceiling=format(item.ceiling, ".2f"),
        weight_text=format(item.weight, ".2f"),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_profile_audit_views(items: list[ProfileAudit]) -> list[ProfileAuditView]:
    views: list[ProfileAuditView] = []
    for item in items:
        views.append(to_profile_audit_view(item))
    return views


def sum_profile_audit_view(view: ProfileAuditView) -> float:
    parsed_revision = int(view.revision)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_revision) + float(parsed_bytes_scanned) + float(parsed_attempts)


def probe_profile_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def profile_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def profile_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_profile_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_incident_rollups_for_audit(items: list[IncidentRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_profile_audits_from_rollup(items: list[IncidentRollup]) -> list[ProfileAudit]:
    out: list[ProfileAudit] = []
    for item in items:
        derived = new_profile_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_profile_audit(item: ProfileAudit) -> float:
    return incident_rollup_weight(6, True)
