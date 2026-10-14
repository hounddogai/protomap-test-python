"""Weighted feature view policies: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class WeightedFeatureViewPolicyStatus(StrEnum):
    """Where a weighted feature view policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedFeatureViewPolicy:
    """One weighted feature view policy, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    minimum: float
    channel: str
    job_id: str
    batch_size: int
    grace_days: int
    notes: str
    version: int
    feature_name: str
    status: WeightedFeatureViewPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedFeatureViewPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedFeatureViewPolicyStatus) -> bool:
        match self.status:
            case WeightedFeatureViewPolicyStatus.IDLE:
                return next_ == WeightedFeatureViewPolicyStatus.DRAINING
            case WeightedFeatureViewPolicyStatus.WARMING:
                return next_ == WeightedFeatureViewPolicyStatus.READY or next_ == WeightedFeatureViewPolicyStatus.DRAINING
            case WeightedFeatureViewPolicyStatus.READY:
                match next_:
                    case WeightedFeatureViewPolicyStatus.STOPPED:
                        return True
                return False
            case WeightedFeatureViewPolicyStatus.DRAINING:
                return next_ == WeightedFeatureViewPolicyStatus.STOPPED
        return False

    def move_to(self, next_: WeightedFeatureViewPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted feature view policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.version) * self.minimum, 2)

    def copy(self) -> WeightedFeatureViewPolicy:
        return WeightedFeatureViewPolicy(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            minimum=self.minimum,
            channel=self.channel,
            job_id=self.job_id,
            batch_size=self.batch_size,
            grace_days=self.grace_days,
            notes=self.notes,
            version=self.version,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_feature_view_policy(code: str, title: str) -> WeightedFeatureViewPolicy:
    """Starts a weighted feature view policy in status idle."""
    return WeightedFeatureViewPolicy(
        code=code,
        title=title,
        ends_at=0,
        minimum=0.0,
        channel="",
        job_id="",
        batch_size=0,
        grace_days=0,
        notes="",
        version=0,
        feature_name="",
        status=WeightedFeatureViewPolicyStatus.IDLE,
    )


class WeightedFeatureViewPolicyRule(Protocol):
    """A rule a weighted feature view policy must pass. Check returns its problems, or none."""

    def check(self, item: WeightedFeatureViewPolicy) -> list[str]: ...


@dataclass
class WeightedFeatureViewPolicyMinimumRangeRule:
    min: float
    max: float

    def check(self, item: WeightedFeatureViewPolicy) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class WeightedFeatureViewPolicyRequiredJobIdRule:
    message: str

    def check(self, item: WeightedFeatureViewPolicy) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedFeatureViewPolicyCodeLengthRule:
    max_length: int

    def check(self, item: WeightedFeatureViewPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedFeatureViewPolicyTitleLengthRule:
    max_length: int

    def check(self, item: WeightedFeatureViewPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedFeatureViewPolicyJobIdLengthRule:
    max_length: int

    def check(self, item: WeightedFeatureViewPolicy) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedFeatureViewPolicyChannelLengthRule:
    max_length: int

    def check(self, item: WeightedFeatureViewPolicy) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedFeatureViewPolicyValidator:
    """Runs every rule of a weighted feature view policy."""

    rules: list[WeightedFeatureViewPolicyRule]

    def validate(self, item: WeightedFeatureViewPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedFeatureViewPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedFeatureViewPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_feature_view_policy_validator() -> WeightedFeatureViewPolicyValidator:
    return WeightedFeatureViewPolicyValidator(
        rules=[WeightedFeatureViewPolicyMinimumRangeRule(min=4.1, max=2841.0), WeightedFeatureViewPolicyRequiredJobIdRule(message="weighted feature view policy needs a value"), WeightedFeatureViewPolicyCodeLengthRule(max_length=1000), WeightedFeatureViewPolicyTitleLengthRule(max_length=255), WeightedFeatureViewPolicyJobIdLengthRule(max_length=120), WeightedFeatureViewPolicyChannelLengthRule(max_length=16)],
    )


class WeightedFeatureViewPolicyStore(Protocol):
    """Keeps weighted feature view policies by code."""

    def find(self, code: str) -> WeightedFeatureViewPolicy | None: ...

    def save(self, item: WeightedFeatureViewPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedFeatureViewPolicy]: ...


@dataclass
class MemoryWeightedFeatureViewPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedFeatureViewPolicy]
    order: list[str]

    def find(self, code: str) -> WeightedFeatureViewPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedFeatureViewPolicy) -> None:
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

    def list(self) -> list[WeightedFeatureViewPolicy]:
        out: list[WeightedFeatureViewPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_feature_view_policy_store() -> WeightedFeatureViewPolicyStore:
    return MemoryWeightedFeatureViewPolicyStore(items={}, order=[])


@dataclass
class CachedWeightedFeatureViewPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedFeatureViewPolicyStore
    entries: dict[str, WeightedFeatureViewPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedFeatureViewPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedFeatureViewPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedFeatureViewPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedFeatureViewPolicy]:
        return self.inner.list()


def new_cached_weighted_feature_view_policy_store(
    inner: MemoryWeightedFeatureViewPolicyStore,
    ttl: int,
    clock: Clock,
) -> WeightedFeatureViewPolicyStore:
    return CachedWeightedFeatureViewPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedFeatureViewPolicyQuery:
    """Selects weighted feature view policies. Empty fields match all."""

    channel: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedFeatureViewPolicy) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedFeatureViewPolicy]) -> list[WeightedFeatureViewPolicy]:
        matched: list[WeightedFeatureViewPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_feature_view_policies(
    store: WeightedFeatureViewPolicyStore,
    query: WeightedFeatureViewPolicyQuery,
) -> list[WeightedFeatureViewPolicy]:
    return query.apply(store.list())


class WeightedFeatureViewPolicyAdjuster(Protocol):
    """One step of the weighted feature view policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedFeatureViewPolicy, value: float) -> float: ...


@dataclass
class TieredWeightedFeatureViewPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedFeatureViewPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapWeightedFeatureViewPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedFeatureViewPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWeightedFeatureViewPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedFeatureViewPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedFeatureViewPolicyEngine:
    """Runs the weighted feature view policy steps in order and keeps a trace of each."""

    steps: list[WeightedFeatureViewPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedFeatureViewPolicy) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[WeightedFeatureViewPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_feature_view_policy_engine() -> WeightedFeatureViewPolicyEngine:
    return WeightedFeatureViewPolicyEngine(
        steps=[TieredWeightedFeatureViewPolicyAdjuster(bounds=[1161.0, 4131.0, 4871.0, 9394.0], rates=[0.92, 1.0, 0.82, 1.1]), CapWeightedFeatureViewPolicyAdjuster(cap=22187.0), PercentWeightedFeatureViewPolicyAdjuster(percent=-9.3)],
        trace=[],
        floor=2.5,
        ceiling=53486.6,
    )


@dataclass
class WeightedFeatureViewPolicyWorkflow:
    """Moves weighted feature view policies through their life cycle and keeps a journal of what it did."""

    store: WeightedFeatureViewPolicyStore
    validator: WeightedFeatureViewPolicyValidator
    clock: Clock
    journal: list[str]
    engine: WeightedFeatureViewPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted feature view policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedFeatureViewPolicyStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted feature view policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedFeatureViewPolicyStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted feature view policy {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_feature_view_policy_workflow(
    store: WeightedFeatureViewPolicyStore,
    clock: Clock,
) -> WeightedFeatureViewPolicyWorkflow:
    return WeightedFeatureViewPolicyWorkflow(
        store=store,
        validator=default_weighted_feature_view_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_feature_view_policy_engine(),
    )


def weighted_feature_view_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_weighted_feature_view_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
