"""Idle cluster profiles: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterProfileStatus(StrEnum):
    """Where a idle cluster profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class IdleClusterProfile:
    """A idle cluster profile as the idle cluster team keeps it."""

    code: str
    title: str
    segment: str
    revision: int
    minimum: float
    channel: str
    version: int
    ratio: float
    bytes_scanned: int
    score: float
    status: IdleClusterProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: IdleClusterProfileStatus) -> bool:
        match self.status:
            case IdleClusterProfileStatus.PROPOSED:
                return next_ == IdleClusterProfileStatus.APPROVED or next_ == IdleClusterProfileStatus.WITHDRAWN
            case IdleClusterProfileStatus.APPROVED:
                return next_ == IdleClusterProfileStatus.WITHDRAWN
            case IdleClusterProfileStatus.REJECTED:
                return next_ == IdleClusterProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: IdleClusterProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'idle cluster profile'} {self.code}"

    def projected_value(self) -> float:
        return round(self.score + float(self.revision), 2)

    def copy(self) -> IdleClusterProfile:
        return IdleClusterProfile(
            code=self.code,
            title=self.title,
            segment=self.segment,
            revision=self.revision,
            minimum=self.minimum,
            channel=self.channel,
            version=self.version,
            ratio=self.ratio,
            bytes_scanned=self.bytes_scanned,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_idle_cluster_profile(code: str, title: str) -> IdleClusterProfile:
    """Starts a idle cluster profile in status proposed."""
    return IdleClusterProfile(
        code=code,
        title=title,
        segment="",
        revision=0,
        minimum=0.0,
        channel="",
        version=0,
        ratio=0.0,
        bytes_scanned=0,
        score=0.0,
        status=IdleClusterProfileStatus.PROPOSED,
    )


class IdleClusterProfileRule(Protocol):
    """A rule a idle cluster profile must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterProfile) -> list[str]: ...


@dataclass
class IdleClusterProfileMinimumRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterProfile) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterProfileVersionRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterProfile) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterProfileRequiredChannelRule:
    message: str

    def check(self, item: IdleClusterProfile) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: IdleClusterProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class IdleClusterProfileValidator:
    """Runs every rule of a idle cluster profile."""

    rules: list[IdleClusterProfileRule]

    def validate(self, item: IdleClusterProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_profile_validator() -> IdleClusterProfileValidator:
    return IdleClusterProfileValidator(
        rules=[IdleClusterProfileMinimumRangeRule(min=8.1, max=4839.6), IdleClusterProfileVersionRangeRule(min=64, max=86400), IdleClusterProfileRequiredChannelRule(message="idle cluster profile needs this field"), IdleClusterProfileAllowedCodeRule(allowed=[])],
    )


class IdleClusterProfileStore(Protocol):
    """Keeps idle cluster profiles by code."""

    def find(self, code: str) -> IdleClusterProfile | None: ...

    def save(self, item: IdleClusterProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterProfile]: ...


@dataclass
class MemoryIdleClusterProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterProfile]
    order: list[str]

    def find(self, code: str) -> IdleClusterProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterProfile) -> None:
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

    def list(self) -> list[IdleClusterProfile]:
        out: list[IdleClusterProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_profile_store() -> IdleClusterProfileStore:
    return MemoryIdleClusterProfileStore(items={}, order=[])


@dataclass
class CachedIdleClusterProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterProfileStore
    entries: dict[str, IdleClusterProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterProfile]:
        return self.inner.list()


def new_cached_idle_cluster_profile_store(
    inner: MemoryIdleClusterProfileStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterProfileStore:
    return CachedIdleClusterProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterProfileQuery:
    """Selects idle cluster profiles. Empty fields match all."""

    segment: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterProfile) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterProfile]) -> list[IdleClusterProfile]:
        matched: list[IdleClusterProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_profiles(
    store: IdleClusterProfileStore,
    query: IdleClusterProfileQuery,
) -> list[IdleClusterProfile]:
    return query.apply(store.list())


class IdleClusterProfileModifier(Protocol):
    """One step of the idle cluster profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterProfile, value: float) -> float: ...


@dataclass
class IdleClusterProfileMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: IdleClusterProfile, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class RoundingIdleClusterProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapIdleClusterProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumIdleClusterProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IdleClusterProfileEngine:
    """Runs the idle cluster profile steps in order and keeps a trace of each."""

    steps: list[IdleClusterProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: IdleClusterProfile) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_idle_cluster_profile_engine() -> IdleClusterProfileEngine:
    return IdleClusterProfileEngine(
        steps=[IdleClusterProfileMinimumOffsetAdjuster(weight=0.81), RoundingIdleClusterProfileAdjuster(step=0.5), CapIdleClusterProfileAdjuster(cap=48105.0), MinimumIdleClusterProfileAdjuster(minimum=30.9)],
        trace=[],
        floor=4.7,
        ceiling=82869.1,
    )


@dataclass
class IdleClusterProfileReport:
    """Totals of idle cluster profiles by segment."""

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


def build_idle_cluster_profile_report(
    title: str,
    items: list[IdleClusterProfile],
    clock: Clock,
) -> IdleClusterProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterProfileService:
    """Moves idle cluster profiles through their life cycle and keeps a journal of what it did."""

    store: IdleClusterProfileStore
    validator: IdleClusterProfileValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster profile {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_idle_cluster_profile_service(store: IdleClusterProfileStore, clock: Clock) -> IdleClusterProfileService:
    return IdleClusterProfileService(
        store=store,
        validator=default_idle_cluster_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_profile_engine(),
    )


def idle_cluster_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_idle_cluster_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_idle_cluster_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def idle_cluster_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
