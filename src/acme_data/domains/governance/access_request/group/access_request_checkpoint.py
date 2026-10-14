"""Access request checkpoints: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.baseline.lenient_consent_rollup import (
    LenientConsentRollup,
    classify_lenient_consent_rollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestCheckpointStatus(StrEnum):
    """Where a access request checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AccessRequestCheckpoint:
    """A access request checkpoint as the access request team keeps it."""

    code: str
    title: str
    column: str
    phone: str
    weight: float
    label: str
    attempts: int
    timezone: str
    freshness_hours: int
    status: AccessRequestCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestCheckpointStatus) -> bool:
        match self.status:
            case AccessRequestCheckpointStatus.IDLE:
                return next_ == AccessRequestCheckpointStatus.READY or next_ == AccessRequestCheckpointStatus.DRAINING
            case AccessRequestCheckpointStatus.WARMING:
                match next_:
                    case AccessRequestCheckpointStatus.READY | AccessRequestCheckpointStatus.STOPPED:
                        return True
                return False
            case AccessRequestCheckpointStatus.READY:
                match next_:
                    case AccessRequestCheckpointStatus.DRAINING | AccessRequestCheckpointStatus.STOPPED:
                        return True
                return False
            case AccessRequestCheckpointStatus.DRAINING:
                return next_ == AccessRequestCheckpointStatus.STOPPED
        return False

    def move_to(self, next_: AccessRequestCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.attempts) * float(self.freshness_hours), 2)

    def copy(self) -> AccessRequestCheckpoint:
        return AccessRequestCheckpoint(
            code=self.code,
            title=self.title,
            column=self.column,
            phone=self.phone,
            weight=self.weight,
            label=self.label,
            attempts=self.attempts,
            timezone=self.timezone,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_access_request_checkpoint(code: str, title: str) -> AccessRequestCheckpoint:
    """Starts a access request checkpoint in status idle."""
    return AccessRequestCheckpoint(
        code=code,
        title=title,
        column="",
        phone="",
        weight=0.0,
        label="",
        attempts=0,
        timezone="",
        freshness_hours=0,
        status=AccessRequestCheckpointStatus.IDLE,
    )


class AccessRequestCheckpointRule(Protocol):
    """A rule a access request checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestCheckpoint) -> list[str]: ...


@dataclass
class AccessRequestCheckpointAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestCheckpoint) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestCheckpointRequiredTitleRule:
    message: str

    def check(self, item: AccessRequestCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestCheckpointRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestCheckpointFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestCheckpoint) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestCheckpointColumnLengthRule:
    max_length: int

    def check(self, item: AccessRequestCheckpoint) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestCheckpointValidator:
    """Runs every rule of a access request checkpoint."""

    rules: list[AccessRequestCheckpointRule]

    def validate(self, item: AccessRequestCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_checkpoint_validator() -> AccessRequestCheckpointValidator:
    return AccessRequestCheckpointValidator(
        rules=[AccessRequestCheckpointAttemptsRangeRule(min=16, max=32), AccessRequestCheckpointRequiredTitleRule(message="access request checkpoint needs an entry"), AccessRequestCheckpointRequiredCodeRule(message="access request checkpoint needs an entry"), AccessRequestCheckpointFreshnessHoursRangeRule(min=64, max=255), AccessRequestCheckpointColumnLengthRule(max_length=120), AccessRequestCheckpointCodePrefixRule(prefix="REF")],
    )


class AccessRequestCheckpointStore(Protocol):
    """Keeps access request checkpoints by code."""

    def find(self, code: str) -> AccessRequestCheckpoint | None: ...

    def save(self, item: AccessRequestCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestCheckpoint]: ...


@dataclass
class MemoryAccessRequestCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestCheckpoint]
    order: list[str]

    def find(self, code: str) -> AccessRequestCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestCheckpoint) -> None:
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

    def list(self) -> list[AccessRequestCheckpoint]:
        out: list[AccessRequestCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_checkpoint_store() -> AccessRequestCheckpointStore:
    return MemoryAccessRequestCheckpointStore(items={}, order=[])


@dataclass
class CachedAccessRequestCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestCheckpointStore
    entries: dict[str, AccessRequestCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestCheckpoint]:
        return self.inner.list()


def new_cached_access_request_checkpoint_store(
    inner: MemoryAccessRequestCheckpointStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestCheckpointStore:
    return CachedAccessRequestCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestCheckpointQuery:
    """Selects access request checkpoints. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestCheckpoint]) -> list[AccessRequestCheckpoint]:
        matched: list[AccessRequestCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_checkpoints(
    store: AccessRequestCheckpointStore,
    query: AccessRequestCheckpointQuery,
) -> list[AccessRequestCheckpoint]:
    return query.apply(store.list())


class AccessRequestCheckpointFactor(Protocol):
    """One step of the access request checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestCheckpoint, value: float) -> float: ...


@dataclass
class PercentAccessRequestCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAccessRequestCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAccessRequestCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAccessRequestCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAccessRequestCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AccessRequestCheckpointFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: AccessRequestCheckpoint, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class AccessRequestCheckpointEngine:
    """Runs the access request checkpoint steps in order and keeps a trace of each."""

    steps: list[AccessRequestCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AccessRequestCheckpoint) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_access_request_checkpoint_engine(flags: Registry) -> AccessRequestCheckpointEngine:
    return AccessRequestCheckpointEngine(
        steps=[PercentAccessRequestCheckpointAdjuster(percent=-2.0), MinimumAccessRequestCheckpointAdjuster(minimum=25.4), RoundingAccessRequestCheckpointAdjuster(step=0.25), CapAccessRequestCheckpointAdjuster(cap=11637.0), FlaggedAccessRequestCheckpointAdjuster(flags=flags, flag="access-request-checkpoint-tiered", percent=3.5), AccessRequestCheckpointFreshnessHoursOffsetAdjuster(weight=1.95)],
        trace=[],
        floor=2.3,
        ceiling=68640.9,
    )


@dataclass
class AccessRequestCheckpointReport:
    """Totals of access request checkpoints by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_access_request_checkpoint_report(
    title: str,
    items: list[AccessRequestCheckpoint],
    clock: Clock,
) -> AccessRequestCheckpointReport:
    groups: dict[str, list[AccessRequestCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AccessRequestCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return AccessRequestCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def access_request_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_access_request_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_lenient_consent_rollups_for_checkpoint(items: list[LenientConsentRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_access_request_checkpoints_from_rollup(
    items: list[LenientConsentRollup],
) -> list[AccessRequestCheckpoint]:
    out: list[AccessRequestCheckpoint] = []
    for item in items:
        derived = new_access_request_checkpoint(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_access_request_checkpoint(item: AccessRequestCheckpoint) -> str:
    return classify_lenient_consent_rollup(item.projected_volume())
