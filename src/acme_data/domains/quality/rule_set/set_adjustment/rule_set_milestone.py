"""Rule set milestones: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.milestone.capped_quarantine_threshold import (
    capped_quarantine_threshold_weight,
)
from acme_data.domains.quality.quarantine.milestone.quarantine_milestone import QuarantineMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RuleSetMilestoneStatus(StrEnum):
    """Where a rule set milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RuleSetMilestone:
    """A rule set milestone. Its code is unique within a tenant."""

    code: str
    title: str
    score: float
    margin: float
    region: str
    batch_size: int
    channel: str
    grace_days: int
    status: RuleSetMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RuleSetMilestoneStatus) -> bool:
        match self.status:
            case RuleSetMilestoneStatus.PLANNED:
                match next_:
                    case RuleSetMilestoneStatus.SCHEDULED | RuleSetMilestoneStatus.IN_PROGRESS:
                        return True
                return False
            case RuleSetMilestoneStatus.SCHEDULED:
                match next_:
                    case RuleSetMilestoneStatus.COMPLETED | RuleSetMilestoneStatus.CANCELLED:
                        return True
                return False
            case RuleSetMilestoneStatus.IN_PROGRESS:
                match next_:
                    case RuleSetMilestoneStatus.COMPLETED | RuleSetMilestoneStatus.CANCELLED:
                        return True
                return False
            case RuleSetMilestoneStatus.COMPLETED:
                return next_ == RuleSetMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: RuleSetMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.batch_size) - self.score, 2)

    def copy(self) -> RuleSetMilestone:
        return RuleSetMilestone(
            code=self.code,
            title=self.title,
            score=self.score,
            margin=self.margin,
            region=self.region,
            batch_size=self.batch_size,
            channel=self.channel,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rule_set_milestone(code: str, title: str) -> RuleSetMilestone:
    """Starts a rule set milestone in status planned."""
    return RuleSetMilestone(
        code=code,
        title=title,
        score=0.0,
        margin=0.0,
        region="",
        batch_size=0,
        channel="",
        grace_days=0,
        status=RuleSetMilestoneStatus.PLANNED,
    )


class RuleSetMilestoneRule(Protocol):
    """A rule a rule set milestone must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetMilestone) -> list[str]: ...


@dataclass
class RuleSetMilestoneRequiredCodeRule:
    message: str

    def check(self, item: RuleSetMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetMilestoneMarginRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetMilestone) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class RuleSetMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: RuleSetMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetMilestoneGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetMilestone) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetMilestoneValidator:
    """Runs every rule of a rule set milestone."""

    rules: list[RuleSetMilestoneRule]

    def validate(self, item: RuleSetMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_milestone_validator() -> RuleSetMilestoneValidator:
    return RuleSetMilestoneValidator(
        rules=[RuleSetMilestoneRequiredCodeRule(message="rule set milestone needs this field"), RuleSetMilestoneMarginRangeRule(min=8.6, max=3807.4), RuleSetMilestoneCodeLengthRule(max_length=3600), RuleSetMilestoneGraceDaysRangeRule(min=3600, max=3600)],
    )


class RuleSetMilestoneStore(Protocol):
    """Keeps rule set milestones by code."""

    def find(self, code: str) -> RuleSetMilestone | None: ...

    def save(self, item: RuleSetMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetMilestone]: ...


@dataclass
class MemoryRuleSetMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetMilestone]
    order: list[str]

    def find(self, code: str) -> RuleSetMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetMilestone) -> None:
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

    def list(self) -> list[RuleSetMilestone]:
        out: list[RuleSetMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_milestone_store() -> RuleSetMilestoneStore:
    return MemoryRuleSetMilestoneStore(items={}, order=[])


@dataclass
class CachedRuleSetMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetMilestoneStore
    entries: dict[str, RuleSetMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetMilestone]:
        return self.inner.list()


def new_cached_rule_set_milestone_store(
    inner: MemoryRuleSetMilestoneStore,
    ttl: int,
    clock: Clock,
) -> RuleSetMilestoneStore:
    return CachedRuleSetMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetMilestoneQuery:
    """Selects rule set milestones. Empty fields match all."""

    region: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetMilestone) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetMilestone]) -> list[RuleSetMilestone]:
        matched: list[RuleSetMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_milestones(store: RuleSetMilestoneStore, query: RuleSetMilestoneQuery) -> list[RuleSetMilestone]:
    return query.apply(store.list())


class RuleSetMilestoneFactor(Protocol):
    """One step of the rule set milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetMilestone, value: float) -> float: ...


@dataclass
class RuleSetMilestoneBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: RuleSetMilestone, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class TieredRuleSetMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionRuleSetMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RuleSetMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRuleSetMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRuleSetMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RuleSetMilestoneEngine:
    """Runs the rule set milestone steps in order and keeps a trace of each."""

    steps: list[RuleSetMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RuleSetMilestone) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rule_set_milestone_engine() -> RuleSetMilestoneEngine:
    return RuleSetMilestoneEngine(
        steps=[RuleSetMilestoneBatchSizeOffsetAdjuster(weight=1.44), TieredRuleSetMilestoneAdjuster(bounds=[2026.0, 9153.0], rates=[0.99, 1.15]), RegionRuleSetMilestoneAdjuster(factors={"east": 1.02, "retail": 0.96}), MinimumRuleSetMilestoneAdjuster(minimum=34.7), RoundingRuleSetMilestoneAdjuster(step=0.25)],
        trace=[],
        floor=2.9,
        ceiling=89522.6,
    )


@dataclass
class RuleSetMilestoneManager:
    """Moves rule set milestones through their life cycle and keeps a journal of what it did."""

    store: RuleSetMilestoneStore
    validator: RuleSetMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetMilestoneStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetMilestoneStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set milestone {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_rule_set_milestone_manager(store: RuleSetMilestoneStore, clock: Clock) -> RuleSetMilestoneManager:
    return RuleSetMilestoneManager(
        store=store,
        validator=default_rule_set_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_milestone_engine(),
    )


def merge_rule_set_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rule_set_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_quarantine_milestones_for_milestone(items: list[QuarantineMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rule_set_milestones_from_milestone(items: list[QuarantineMilestone]) -> list[RuleSetMilestone]:
    out: list[RuleSetMilestone] = []
    for item in items:
        derived = new_rule_set_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_rule_set_milestone(item: RuleSetMilestone) -> float:
    return capped_quarantine_threshold_weight(5, True)
