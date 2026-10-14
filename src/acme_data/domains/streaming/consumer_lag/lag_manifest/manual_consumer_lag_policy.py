"""Manual consumer lag policies: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.assignment.tiered_consumer_lag_milestone import (
    TieredConsumerLagMilestone,
    tiered_consumer_lag_milestone_weight,
)
from acme_data.domains.streaming.partition_plan.segment.adaptive_partition_plan_cycle import (
    classify_adaptive_partition_plan_cycle,
)
from acme_data.domains.streaming.partition_plan.segment.manual_partition_plan_adjustment import (
    ManualPartitionPlanAdjustment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ManualConsumerLagPolicyStatus(StrEnum):
    """Where a manual consumer lag policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualConsumerLagPolicy:
    """The record of a manual consumer lag policy and its current status."""

    code: str
    name: str
    owner_team: str
    country: str
    sequence: int
    accuracy: float
    margin: float
    batch_size: int
    schema_version: int
    cost: float
    column: str
    status: ManualConsumerLagPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsumerLagPolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualConsumerLagPolicyStatus) -> bool:
        match self.status:
            case ManualConsumerLagPolicyStatus.CREATED:
                return next_ == ManualConsumerLagPolicyStatus.VALIDATED or next_ == ManualConsumerLagPolicyStatus.RETIRED
            case ManualConsumerLagPolicyStatus.VALIDATED:
                match next_:
                    case ManualConsumerLagPolicyStatus.PUBLISHED:
                        return True
                return False
            case ManualConsumerLagPolicyStatus.PUBLISHED:
                match next_:
                    case ManualConsumerLagPolicyStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualConsumerLagPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consumer lag policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_exposure(self) -> float:
        return round(self.cost * float(self.sequence), 2)

    def copy(self) -> ManualConsumerLagPolicy:
        return ManualConsumerLagPolicy(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            country=self.country,
            sequence=self.sequence,
            accuracy=self.accuracy,
            margin=self.margin,
            batch_size=self.batch_size,
            schema_version=self.schema_version,
            cost=self.cost,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_consumer_lag_policy(code: str, name: str) -> ManualConsumerLagPolicy:
    """Starts a manual consumer lag policy in status created."""
    return ManualConsumerLagPolicy(
        code=code,
        name=name,
        owner_team="",
        country="",
        sequence=0,
        accuracy=0.0,
        margin=0.0,
        batch_size=0,
        schema_version=0,
        cost=0.0,
        column="",
        status=ManualConsumerLagPolicyStatus.CREATED,
    )


class ManualConsumerLagPolicyRule(Protocol):
    """A rule a manual consumer lag policy must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsumerLagPolicy) -> list[str]: ...


@dataclass
class ManualConsumerLagPolicyOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ManualConsumerLagPolicy) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsumerLagPolicyCountryLengthRule:
    max_length: int

    def check(self, item: ManualConsumerLagPolicy) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsumerLagPolicyCodePrefixRule:
    prefix: str

    def check(self, item: ManualConsumerLagPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualConsumerLagPolicyValidator:
    """Runs every rule of a manual consumer lag policy."""

    rules: list[ManualConsumerLagPolicyRule]

    def validate(self, item: ManualConsumerLagPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConsumerLagPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsumerLagPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consumer_lag_policy_validator() -> ManualConsumerLagPolicyValidator:
    return ManualConsumerLagPolicyValidator(
        rules=[ManualConsumerLagPolicyOwnerTeamLengthRule(max_length=80), ManualConsumerLagPolicyCountryLengthRule(max_length=32), ManualConsumerLagPolicyCodePrefixRule(prefix="REF")],
    )


class ManualConsumerLagPolicyStore(Protocol):
    """Keeps manual consumer lag policies by code."""

    def find(self, code: str) -> ManualConsumerLagPolicy | None: ...

    def save(self, item: ManualConsumerLagPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConsumerLagPolicy]: ...


@dataclass
class MemoryManualConsumerLagPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConsumerLagPolicy]
    order: list[str]

    def find(self, code: str) -> ManualConsumerLagPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConsumerLagPolicy) -> None:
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

    def list(self) -> list[ManualConsumerLagPolicy]:
        out: list[ManualConsumerLagPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_consumer_lag_policy_store() -> ManualConsumerLagPolicyStore:
    return MemoryManualConsumerLagPolicyStore(items={}, order=[])


@dataclass
class CachedManualConsumerLagPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConsumerLagPolicyStore
    entries: dict[str, ManualConsumerLagPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConsumerLagPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConsumerLagPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConsumerLagPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConsumerLagPolicy]:
        return self.inner.list()


def new_cached_manual_consumer_lag_policy_store(
    inner: MemoryManualConsumerLagPolicyStore,
    ttl: int,
    clock: Clock,
) -> ManualConsumerLagPolicyStore:
    return CachedManualConsumerLagPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConsumerLagPolicyQuery:
    """Selects manual consumer lag policies. Empty fields match all."""

    owner_team: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConsumerLagPolicy) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConsumerLagPolicy]) -> list[ManualConsumerLagPolicy]:
        matched: list[ManualConsumerLagPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_consumer_lag_policies(
    store: ManualConsumerLagPolicyStore,
    query: ManualConsumerLagPolicyQuery,
) -> list[ManualConsumerLagPolicy]:
    return query.apply(store.list())


class ManualConsumerLagPolicyAdjuster(Protocol):
    """One step of the manual consumer lag policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualConsumerLagPolicy, value: float) -> float: ...


@dataclass
class CapManualConsumerLagPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualConsumerLagPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredManualConsumerLagPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualConsumerLagPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentManualConsumerLagPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualConsumerLagPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualConsumerLagPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualConsumerLagPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedManualConsumerLagPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualConsumerLagPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualConsumerLagPolicyEngine:
    """Runs the manual consumer lag policy steps in order and keeps a trace of each."""

    steps: list[ManualConsumerLagPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualConsumerLagPolicy) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[ManualConsumerLagPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_consumer_lag_policy_engine(flags: Registry) -> ManualConsumerLagPolicyEngine:
    return ManualConsumerLagPolicyEngine(
        steps=[CapManualConsumerLagPolicyAdjuster(cap=29347.0), TieredManualConsumerLagPolicyAdjuster(bounds=[2151.0, 7699.0], rates=[0.81, 1.19]), PercentManualConsumerLagPolicyAdjuster(percent=-11.7), MinimumManualConsumerLagPolicyAdjuster(minimum=5.8), FlaggedManualConsumerLagPolicyAdjuster(flags=flags, flag="manual-consumer-lag-policy-scheduled", percent=2.8)],
        trace=[],
        floor=0.8,
        ceiling=50609.5,
    )


@dataclass
class ManualConsumerLagPolicyView:
    """How screens and exports show a manual consumer lag policy."""

    code: str
    name: str
    owner_team: str
    country: str
    sequence: str
    accuracy: str
    margin: str
    batch_size_text: str
    schema_version: str
    cost: str
    column: str
    status_label: str


def to_manual_consumer_lag_policy_view(item: ManualConsumerLagPolicy) -> ManualConsumerLagPolicyView:
    return ManualConsumerLagPolicyView(
        code=truncate(item.code, 40),
        name=item.name,
        owner_team=item.owner_team,
        country=item.country,
        sequence=str(item.sequence),
        accuracy=format(item.accuracy, ".2f"),
        margin=format(item.margin, ".2f"),
        batch_size_text=str(item.batch_size),
        schema_version=str(item.schema_version),
        cost=format(item.cost, ".2f"),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_manual_consumer_lag_policy_views(items: list[ManualConsumerLagPolicy]) -> list[ManualConsumerLagPolicyView]:
    views: list[ManualConsumerLagPolicyView] = []
    for item in items:
        views.append(to_manual_consumer_lag_policy_view(item))
    return views


def sum_manual_consumer_lag_policy_view(view: ManualConsumerLagPolicyView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_accuracy = float(view.accuracy)
    parsed_margin = float(view.margin)
    return float(parsed_sequence) + parsed_accuracy + parsed_margin


def manual_consumer_lag_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_consumer_lag_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99744.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99744.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_consumer_lag_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_manual_partition_plan_adjustments_for_policy(
    items: list[ManualPartitionPlanAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_manual_consumer_lag_policies_from_adjustment(
    items: list[ManualPartitionPlanAdjustment],
) -> list[ManualConsumerLagPolicy]:
    out: list[ManualConsumerLagPolicy] = []
    for item in items:
        derived = new_manual_consumer_lag_policy(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_manual_consumer_lag_policy(item: ManualConsumerLagPolicy) -> str:
    return classify_adaptive_partition_plan_cycle(item.projected_exposure())


def summarize_tiered_consumer_lag_milestones_for_policy(
    items: list[TieredConsumerLagMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_manual_consumer_lag_policies_from_milestone(
    items: list[TieredConsumerLagMilestone],
) -> list[ManualConsumerLagPolicy]:
    out: list[ManualConsumerLagPolicy] = []
    for item in items:
        derived = new_manual_consumer_lag_policy(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_manual_consumer_lag_policy(item: ManualConsumerLagPolicy) -> float:
    return tiered_consumer_lag_milestone_weight(6, True)
