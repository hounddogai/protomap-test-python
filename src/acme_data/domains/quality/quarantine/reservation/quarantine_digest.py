"""Quarantine digests: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.agreement.scheduled_incident_baseline import (
    ScheduledIncidentBaseline,
    classify_scheduled_incident_baseline,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QuarantineDigestStatus(StrEnum):
    """Where a quarantine digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QuarantineDigest:
    """One quarantine digest, with what the planners need to act on it."""

    code: str
    name: str
    revision: int
    sample_rate: float
    unit: str
    phone: str
    version: int
    status: QuarantineDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QuarantineDigestStatus) -> bool:
        match self.status:
            case QuarantineDigestStatus.PLANNED:
                return next_ == QuarantineDigestStatus.IN_PROGRESS or next_ == QuarantineDigestStatus.COMPLETED
            case QuarantineDigestStatus.SCHEDULED:
                match next_:
                    case QuarantineDigestStatus.IN_PROGRESS | QuarantineDigestStatus.CANCELLED:
                        return True
                return False
            case QuarantineDigestStatus.IN_PROGRESS:
                return next_ == QuarantineDigestStatus.COMPLETED or next_ == QuarantineDigestStatus.CANCELLED
            case QuarantineDigestStatus.COMPLETED:
                return next_ == QuarantineDigestStatus.CANCELLED
        return False

    def move_to(self, next_: QuarantineDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'quarantine digest'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.version) - float(self.revision), 2)

    def copy(self) -> QuarantineDigest:
        return QuarantineDigest(
            code=self.code,
            name=self.name,
            revision=self.revision,
            sample_rate=self.sample_rate,
            unit=self.unit,
            phone=self.phone,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_quarantine_digest(code: str, name: str) -> QuarantineDigest:
    """Starts a quarantine digest in status planned."""
    return QuarantineDigest(
        code=code,
        name=name,
        revision=0,
        sample_rate=0.0,
        unit="",
        phone="",
        version=0,
        status=QuarantineDigestStatus.PLANNED,
    )


class QuarantineDigestRule(Protocol):
    """A rule a quarantine digest must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineDigest) -> list[str]: ...


@dataclass
class QuarantineDigestRequiredNameRule:
    message: str

    def check(self, item: QuarantineDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineDigestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QuarantineDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class QuarantineDigestRequiredCodeRule:
    message: str

    def check(self, item: QuarantineDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineDigestRequiredPhoneRule:
    message: str

    def check(self, item: QuarantineDigest) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineDigestValidator:
    """Runs every rule of a quarantine digest."""

    rules: list[QuarantineDigestRule]

    def validate(self, item: QuarantineDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_digest_validator() -> QuarantineDigestValidator:
    return QuarantineDigestValidator(
        rules=[QuarantineDigestRequiredNameRule(message="quarantine digest needs an entry"), QuarantineDigestAllowedCodeRule(allowed=["seasonal", "manual"]), QuarantineDigestRequiredCodeRule(message="quarantine digest needs a value"), QuarantineDigestRequiredPhoneRule(message="quarantine digest needs an entry")],
    )


class QuarantineDigestStore(Protocol):
    """Keeps quarantine digests by code."""

    def find(self, code: str) -> QuarantineDigest | None: ...

    def save(self, item: QuarantineDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineDigest]: ...


@dataclass
class MemoryQuarantineDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineDigest]
    order: list[str]

    def find(self, code: str) -> QuarantineDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineDigest) -> None:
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

    def list(self) -> list[QuarantineDigest]:
        out: list[QuarantineDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_digest_store() -> QuarantineDigestStore:
    return MemoryQuarantineDigestStore(items={}, order=[])


@dataclass
class CachedQuarantineDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineDigestStore
    entries: dict[str, QuarantineDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineDigest]:
        return self.inner.list()


def new_cached_quarantine_digest_store(
    inner: MemoryQuarantineDigestStore,
    ttl: int,
    clock: Clock,
) -> QuarantineDigestStore:
    return CachedQuarantineDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineDigestQuery:
    """Selects quarantine digests. Empty fields match all."""

    unit: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineDigest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineDigest]) -> list[QuarantineDigest]:
        matched: list[QuarantineDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_digests(store: QuarantineDigestStore, query: QuarantineDigestQuery) -> list[QuarantineDigest]:
    return query.apply(store.list())


class QuarantineDigestFactor(Protocol):
    """One step of the quarantine digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineDigest, value: float) -> float: ...


@dataclass
class CapQuarantineDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingQuarantineDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantineDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedQuarantineDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QuarantineDigestRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: QuarantineDigest, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class QuarantineDigestEngine:
    """Runs the quarantine digest steps in order and keeps a trace of each."""

    steps: list[QuarantineDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QuarantineDigest) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_quarantine_digest_engine(flags: Registry) -> QuarantineDigestEngine:
    return QuarantineDigestEngine(
        steps=[CapQuarantineDigestAdjuster(cap=13347.0), RoundingQuarantineDigestAdjuster(step=5.0), FlaggedQuarantineDigestAdjuster(flags=flags, flag="quarantine-digest-regional", percent=4.5), QuarantineDigestRevisionOffsetAdjuster(weight=1.72)],
        trace=[],
        floor=4.8,
        ceiling=41708.1,
    )


@dataclass
class QuarantineDigestView:
    """How screens and exports show a quarantine digest."""

    code_text: str
    name: str
    revision: str
    sample_rate: str
    unit: str
    phone: str
    version: str
    status_label: str


def to_quarantine_digest_view(item: QuarantineDigest) -> QuarantineDigestView:
    return QuarantineDigestView(
        code_text=item.code,
        name=item.name,
        revision=str(item.revision),
        sample_rate=format(item.sample_rate, ".2f"),
        unit=item.unit,
        phone=item.phone,
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_digest_views(items: list[QuarantineDigest]) -> list[QuarantineDigestView]:
    views: list[QuarantineDigestView] = []
    for item in items:
        views.append(to_quarantine_digest_view(item))
    return views


def sum_quarantine_digest_view(view: QuarantineDigestView) -> float:
    parsed_revision = int(view.revision)
    parsed_sample_rate = float(view.sample_rate)
    parsed_version = int(view.version)
    return float(parsed_revision) + parsed_sample_rate + float(parsed_version)


def quarantine_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18387.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18387.0:
            break
        spent += amount
        accepted += 1
    return accepted


def quarantine_digest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def quarantine_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_quarantine_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_scheduled_incident_baselines_for_digest(items: list[ScheduledIncidentBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_quarantine_digests_from_baseline(items: list[ScheduledIncidentBaseline]) -> list[QuarantineDigest]:
    out: list[QuarantineDigest] = []
    for item in items:
        derived = new_quarantine_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_quarantine_digest(item: QuarantineDigest) -> str:
    return classify_scheduled_incident_baseline(item.weighted_total())
