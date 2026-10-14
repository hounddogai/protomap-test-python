"""Retention policies: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.rule.access_request_rule import access_request_rule_weight
from acme_data.domains.governance.access_request.rule.access_request_summary import AccessRequestSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RetentionPolicyStatus(StrEnum):
    """Where a retention policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RetentionPolicy:
    """One retention policy, with what the planners need to act on it."""

    code: str
    name: str
    active: bool
    capacity: int
    approved: bool
    ends_at: int
    freshness_hours: int
    status: RetentionPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionPolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionPolicyStatus) -> bool:
        match self.status:
            case RetentionPolicyStatus.CREATED:
                match next_:
                    case RetentionPolicyStatus.VALIDATED | RetentionPolicyStatus.PUBLISHED:
                        return True
                return False
            case RetentionPolicyStatus.VALIDATED:
                return next_ == RetentionPolicyStatus.PUBLISHED
            case RetentionPolicyStatus.PUBLISHED:
                match next_:
                    case RetentionPolicyStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_exposure(self) -> float:
        return round(float(self.ends_at) - float(self.freshness_hours), 2)

    def copy(self) -> RetentionPolicy:
        return RetentionPolicy(
            code=self.code,
            name=self.name,
            active=self.active,
            capacity=self.capacity,
            approved=self.approved,
            ends_at=self.ends_at,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_policy(code: str, name: str) -> RetentionPolicy:
    """Starts a retention policy in status created."""
    return RetentionPolicy(
        code=code,
        name=name,
        active=False,
        capacity=0,
        approved=False,
        ends_at=0,
        freshness_hours=0,
        status=RetentionPolicyStatus.CREATED,
    )


class RetentionPolicyRule(Protocol):
    """A rule a retention policy must pass. Check returns its problems, or none."""

    def check(self, item: RetentionPolicy) -> list[str]: ...


@dataclass
class RetentionPolicyCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RetentionPolicy) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionPolicyNameLengthRule:
    max_length: int

    def check(self, item: RetentionPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionPolicyFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RetentionPolicy) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionPolicyEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: RetentionPolicy) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class RetentionPolicyCodeLengthRule:
    max_length: int

    def check(self, item: RetentionPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionPolicyValidator:
    """Runs every rule of a retention policy."""

    rules: list[RetentionPolicyRule]

    def validate(self, item: RetentionPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_policy_validator() -> RetentionPolicyValidator:
    return RetentionPolicyValidator(
        rules=[RetentionPolicyCapacityRangeRule(min=32, max=255), RetentionPolicyNameLengthRule(max_length=1000), RetentionPolicyFreshnessHoursRangeRule(min=16, max=80), RetentionPolicyEndsAtRangeRule(min=16, max=86400), RetentionPolicyCodeLengthRule(max_length=32)],
    )


class RetentionPolicyStore(Protocol):
    """Keeps retention policies by code."""

    def find(self, code: str) -> RetentionPolicy | None: ...

    def save(self, item: RetentionPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionPolicy]: ...


@dataclass
class MemoryRetentionPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionPolicy]
    order: list[str]

    def find(self, code: str) -> RetentionPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionPolicy) -> None:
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

    def list(self) -> list[RetentionPolicy]:
        out: list[RetentionPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_policy_store() -> RetentionPolicyStore:
    return MemoryRetentionPolicyStore(items={}, order=[])


@dataclass
class CachedRetentionPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionPolicyStore
    entries: dict[str, RetentionPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionPolicy]:
        return self.inner.list()


def new_cached_retention_policy_store(
    inner: MemoryRetentionPolicyStore,
    ttl: int,
    clock: Clock,
) -> RetentionPolicyStore:
    return CachedRetentionPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionPolicyQuery:
    """Selects retention policies. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionPolicy]) -> list[RetentionPolicy]:
        matched: list[RetentionPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_policies(store: RetentionPolicyStore, query: RetentionPolicyQuery) -> list[RetentionPolicy]:
    return query.apply(store.list())


class RetentionPolicyModifier(Protocol):
    """One step of the retention policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionPolicy, value: float) -> float: ...


@dataclass
class RetentionPolicyFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: RetentionPolicy, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentRetentionPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRetentionPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRetentionPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRetentionPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RetentionPolicyEngine:
    """Runs the retention policy steps in order and keeps a trace of each."""

    steps: list[RetentionPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RetentionPolicy) -> float:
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

    def evaluate_all(self, items: list[RetentionPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_retention_policy_engine(flags: Registry) -> RetentionPolicyEngine:
    return RetentionPolicyEngine(
        steps=[RetentionPolicyFreshnessHoursOffsetAdjuster(weight=0.11), PercentRetentionPolicyAdjuster(percent=5.4), FlaggedRetentionPolicyAdjuster(flags=flags, flag="retention-policy-global", percent=-9.1), CapRetentionPolicyAdjuster(cap=5673.0), TieredRetentionPolicyAdjuster(bounds=[3442.0, 5352.0], rates=[0.82, 1.16])],
        trace=[],
        floor=4.4,
        ceiling=21626.8,
    )


@dataclass
class RetentionPolicyView:
    """How screens and exports show a retention policy."""

    code_text: str
    name: str
    active: str
    capacity: str
    approved: str
    ends_at: str
    freshness_hours: str
    status_label: str


def to_retention_policy_view(item: RetentionPolicy) -> RetentionPolicyView:
    return RetentionPolicyView(
        code_text=item.code,
        name=item.name,
        active=f"{item.active}",
        capacity=str(item.capacity),
        approved=f"{item.approved}",
        ends_at=str(item.ends_at),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_retention_policy_views(items: list[RetentionPolicy]) -> list[RetentionPolicyView]:
    views: list[RetentionPolicyView] = []
    for item in items:
        views.append(to_retention_policy_view(item))
    return views


def sum_retention_policy_view(view: RetentionPolicyView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_ends_at = int(view.ends_at)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_capacity) + float(parsed_ends_at) + float(parsed_freshness_hours)


@dataclass
class RetentionPolicyCoordinator:
    """Moves retention policies through their life cycle and keeps a journal of what it did."""

    store: RetentionPolicyStore
    validator: RetentionPolicyValidator
    clock: Clock
    journal: list[str]
    engine: RetentionPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionPolicyStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionPolicyStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention policy {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_retention_policy_coordinator(
    store: RetentionPolicyStore,
    clock: Clock,
    flags: Registry,
) -> RetentionPolicyCoordinator:
    return RetentionPolicyCoordinator(
        store=store,
        validator=default_retention_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_policy_engine(flags),
    )


def retention_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5956.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5956.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_retention_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_retention_policy(score: float) -> str:
    """Names the band a retention policy score falls in."""
    if score < 13.2:
        return "watch"
    if score < 46.7:
        return "ok"
    if score < 96.0:
        return "high"
    return "critical"


def retention_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_access_request_summaries_for_policy(items: list[AccessRequestSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_retention_policies_from_summary(items: list[AccessRequestSummary]) -> list[RetentionPolicy]:
    out: list[RetentionPolicy] = []
    for item in items:
        derived = new_retention_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_retention_policy(item: RetentionPolicy) -> float:
    return access_request_rule_weight(6, True)
