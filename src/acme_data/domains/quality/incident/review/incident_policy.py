"""Incident policies: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentPolicyStatus(StrEnum):
    """Where a incident policy is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IncidentPolicy:
    """One incident policy, with what the planners need to act on it."""

    code: str
    name: str
    segment: str
    channel: str
    ceiling: float
    timezone: str
    currency: str
    created_at: int
    country: str
    status: IncidentPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentPolicyStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IncidentPolicyStatus) -> bool:
        match self.status:
            case IncidentPolicyStatus.NEW:
                return next_ == IncidentPolicyStatus.QUEUED or next_ == IncidentPolicyStatus.RUNNING
            case IncidentPolicyStatus.QUEUED:
                return next_ == IncidentPolicyStatus.DONE
            case IncidentPolicyStatus.RUNNING:
                match next_:
                    case IncidentPolicyStatus.FAILED:
                        return True
                return False
            case IncidentPolicyStatus.DONE:
                match next_:
                    case IncidentPolicyStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'incident policy'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.created_at) * self.ceiling, 2)

    def copy(self) -> IncidentPolicy:
        return IncidentPolicy(
            code=self.code,
            name=self.name,
            segment=self.segment,
            channel=self.channel,
            ceiling=self.ceiling,
            timezone=self.timezone,
            currency=self.currency,
            created_at=self.created_at,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_incident_policy(code: str, name: str) -> IncidentPolicy:
    """Starts a incident policy in status new."""
    return IncidentPolicy(
        code=code,
        name=name,
        segment="",
        channel="",
        ceiling=0.0,
        timezone="",
        currency="",
        created_at=0,
        country="",
        status=IncidentPolicyStatus.NEW,
    )


class IncidentPolicyRule(Protocol):
    """A rule a incident policy must pass. Check returns its problems, or none."""

    def check(self, item: IncidentPolicy) -> list[str]: ...


@dataclass
class IncidentPolicyChannelLengthRule:
    max_length: int

    def check(self, item: IncidentPolicy) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentPolicyRequiredCodeRule:
    message: str

    def check(self, item: IncidentPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentPolicyCodeLengthRule:
    max_length: int

    def check(self, item: IncidentPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentPolicyNameLengthRule:
    max_length: int

    def check(self, item: IncidentPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentPolicySegmentLengthRule:
    max_length: int

    def check(self, item: IncidentPolicy) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentPolicyValidator:
    """Runs every rule of a incident policy."""

    rules: list[IncidentPolicyRule]

    def validate(self, item: IncidentPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_policy_validator() -> IncidentPolicyValidator:
    return IncidentPolicyValidator(
        rules=[IncidentPolicyChannelLengthRule(max_length=16), IncidentPolicyRequiredCodeRule(message="incident policy needs a value"), IncidentPolicyCodeLengthRule(max_length=86400), IncidentPolicyNameLengthRule(max_length=80), IncidentPolicySegmentLengthRule(max_length=1000)],
    )


class IncidentPolicyStore(Protocol):
    """Keeps incident policies by code."""

    def find(self, code: str) -> IncidentPolicy | None: ...

    def save(self, item: IncidentPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentPolicy]: ...


@dataclass
class MemoryIncidentPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentPolicy]
    order: list[str]

    def find(self, code: str) -> IncidentPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentPolicy) -> None:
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

    def list(self) -> list[IncidentPolicy]:
        out: list[IncidentPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_policy_store() -> IncidentPolicyStore:
    return MemoryIncidentPolicyStore(items={}, order=[])


@dataclass
class CachedIncidentPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentPolicyStore
    entries: dict[str, IncidentPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentPolicy]:
        return self.inner.list()


def new_cached_incident_policy_store(
    inner: MemoryIncidentPolicyStore,
    ttl: int,
    clock: Clock,
) -> IncidentPolicyStore:
    return CachedIncidentPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentPolicyQuery:
    """Selects incident policies. Empty fields match all."""

    segment: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentPolicy) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentPolicy]) -> list[IncidentPolicy]:
        matched: list[IncidentPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_policies(store: IncidentPolicyStore, query: IncidentPolicyQuery) -> list[IncidentPolicy]:
    return query.apply(store.list())


class IncidentPolicyAdjuster(Protocol):
    """One step of the incident policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentPolicy, value: float) -> float: ...


@dataclass
class IncidentPolicyCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: IncidentPolicy, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class FlaggedIncidentPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumIncidentPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IncidentPolicyEngine:
    """Runs the incident policy steps in order and keeps a trace of each."""

    steps: list[IncidentPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IncidentPolicy) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_incident_policy_engine(flags: Registry) -> IncidentPolicyEngine:
    return IncidentPolicyEngine(
        steps=[IncidentPolicyCreatedAtOffsetAdjuster(weight=0.59), FlaggedIncidentPolicyAdjuster(flags=flags, flag="incident-policy-manual", percent=0.2), MinimumIncidentPolicyAdjuster(minimum=4.0)],
        trace=[],
        floor=1.3,
        ceiling=69974.5,
    )


@dataclass
class IncidentPolicyReport:
    """Totals of incident policies by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_incident_policy_report(title: str, items: list[IncidentPolicy], clock: Clock) -> IncidentPolicyReport:
    groups: dict[str, list[IncidentPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return IncidentPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IncidentPolicyDesk:
    """Moves incident policies through their life cycle and keeps a journal of what it did."""

    store: IncidentPolicyStore
    validator: IncidentPolicyValidator
    clock: Clock
    journal: list[str]
    engine: IncidentPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentPolicyStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentPolicyStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident policy {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_incident_policy_desk(store: IncidentPolicyStore, clock: Clock, flags: Registry) -> IncidentPolicyDesk:
    return IncidentPolicyDesk(
        store=store,
        validator=default_incident_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_policy_engine(flags),
    )


def normalize_incident_policy_code(code: str) -> str:
    """Puts a incident policy code in its canonical IP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IP-"):
        return clean
    return f"IP-{clean.replace(' ', '-')}"


def incident_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
