"""Tiered retention plans: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredRetentionPlanStatus(StrEnum):
    """Where a tiered retention plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredRetentionPlan:
    """One tiered retention plan, with what the planners need to act on it."""

    code: str
    title: str
    schema_version: int
    feature_name: str
    discount: float
    score: float
    limit: int
    attributes: dict[str, str]
    channel: str
    partition: str
    timezone: str
    status: TieredRetentionPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRetentionPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredRetentionPlanStatus) -> bool:
        match self.status:
            case TieredRetentionPlanStatus.OPEN:
                return next_ == TieredRetentionPlanStatus.RESOLVED or next_ == TieredRetentionPlanStatus.REOPENED
            case TieredRetentionPlanStatus.IN_REVIEW:
                return next_ == TieredRetentionPlanStatus.REOPENED or next_ == TieredRetentionPlanStatus.ARCHIVED
            case TieredRetentionPlanStatus.RESOLVED:
                match next_:
                    case TieredRetentionPlanStatus.ARCHIVED:
                        return True
                return False
            case TieredRetentionPlanStatus.REOPENED:
                match next_:
                    case TieredRetentionPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredRetentionPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered retention plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'tiered retention plan'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.score - float(self.schema_version), 2)

    def copy(self) -> TieredRetentionPlan:
        return TieredRetentionPlan(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            feature_name=self.feature_name,
            discount=self.discount,
            score=self.score,
            limit=self.limit,
            attributes=self.attributes,
            channel=self.channel,
            partition=self.partition,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tiered_retention_plan(code: str, title: str) -> TieredRetentionPlan:
    """Starts a tiered retention plan in status open."""
    return TieredRetentionPlan(
        code=code,
        title=title,
        schema_version=0,
        feature_name="",
        discount=0.0,
        score=0.0,
        limit=0,
        attributes={},
        channel="",
        partition="",
        timezone="",
        status=TieredRetentionPlanStatus.OPEN,
    )


class TieredRetentionPlanRule(Protocol):
    """A rule a tiered retention plan must pass. Check returns its problems, or none."""

    def check(self, item: TieredRetentionPlan) -> list[str]: ...


@dataclass
class TieredRetentionPlanRequiredTitleRule:
    message: str

    def check(self, item: TieredRetentionPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRetentionPlanScoreRangeRule:
    min: float
    max: float

    def check(self, item: TieredRetentionPlan) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class TieredRetentionPlanRequiredFeatureNameRule:
    message: str

    def check(self, item: TieredRetentionPlan) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRetentionPlanRequiredChannelRule:
    message: str

    def check(self, item: TieredRetentionPlan) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRetentionPlanValidator:
    """Runs every rule of a tiered retention plan."""

    rules: list[TieredRetentionPlanRule]

    def validate(self, item: TieredRetentionPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredRetentionPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRetentionPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_retention_plan_validator() -> TieredRetentionPlanValidator:
    return TieredRetentionPlanValidator(
        rules=[TieredRetentionPlanRequiredTitleRule(message="tiered retention plan needs an entry"), TieredRetentionPlanScoreRangeRule(min=8.8, max=1968.2), TieredRetentionPlanRequiredFeatureNameRule(message="tiered retention plan needs an entry"), TieredRetentionPlanRequiredChannelRule(message="tiered retention plan needs this field")],
    )


class TieredRetentionPlanStore(Protocol):
    """Keeps tiered retention plans by code."""

    def find(self, code: str) -> TieredRetentionPlan | None: ...

    def save(self, item: TieredRetentionPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRetentionPlan]: ...


@dataclass
class MemoryTieredRetentionPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRetentionPlan]
    order: list[str]

    def find(self, code: str) -> TieredRetentionPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRetentionPlan) -> None:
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

    def list(self) -> list[TieredRetentionPlan]:
        out: list[TieredRetentionPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_retention_plan_store() -> TieredRetentionPlanStore:
    return MemoryTieredRetentionPlanStore(items={}, order=[])


@dataclass
class CachedTieredRetentionPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRetentionPlanStore
    entries: dict[str, TieredRetentionPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRetentionPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRetentionPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRetentionPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRetentionPlan]:
        return self.inner.list()


def new_cached_tiered_retention_plan_store(
    inner: MemoryTieredRetentionPlanStore,
    ttl: int,
    clock: Clock,
) -> TieredRetentionPlanStore:
    return CachedTieredRetentionPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRetentionPlanQuery:
    """Selects tiered retention plans. Empty fields match all."""

    channel: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRetentionPlan) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRetentionPlan]) -> list[TieredRetentionPlan]:
        matched: list[TieredRetentionPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_retention_plans(
    store: TieredRetentionPlanStore,
    query: TieredRetentionPlanQuery,
) -> list[TieredRetentionPlan]:
    return query.apply(store.list())


class TieredRetentionPlanAdjuster(Protocol):
    """One step of the tiered retention plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredRetentionPlan, value: float) -> float: ...


@dataclass
class TieredTieredRetentionPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredRetentionPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredRetentionPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredRetentionPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedTieredRetentionPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredRetentionPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredRetentionPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredRetentionPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelTieredRetentionPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: TieredRetentionPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRetentionPlanEngine:
    """Runs the tiered retention plan steps in order and keeps a trace of each."""

    steps: list[TieredRetentionPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredRetentionPlan) -> float:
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

    def evaluate_all(self, items: list[TieredRetentionPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_retention_plan_engine(flags: Registry) -> TieredRetentionPlanEngine:
    return TieredRetentionPlanEngine(
        steps=[TieredTieredRetentionPlanAdjuster(bounds=[2764.0, 9068.0], rates=[1.09, 1.05]), CapTieredRetentionPlanAdjuster(cap=13235.0), FlaggedTieredRetentionPlanAdjuster(flags=flags, flag="tiered-retention-plan-adaptive", percent=-3.5), RoundingTieredRetentionPlanAdjuster(step=0.05), ChannelTieredRetentionPlanAdjuster(factors={"central": 1.1, "south": 1.33, "retail": 0.8})],
        trace=[],
        floor=0.1,
        ceiling=41414.7,
    )


@dataclass
class TieredRetentionPlanDesk:
    """Moves tiered retention plans through their life cycle and keeps a journal of what it did."""

    store: TieredRetentionPlanStore
    validator: TieredRetentionPlanValidator
    clock: Clock
    journal: list[str]
    engine: TieredRetentionPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered retention plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredRetentionPlanStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered retention plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredRetentionPlanStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered retention plan {code} not found")
        result = self.engine.evaluate(item)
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


def new_tiered_retention_plan_desk(
    store: TieredRetentionPlanStore,
    clock: Clock,
    flags: Registry,
) -> TieredRetentionPlanDesk:
    return TieredRetentionPlanDesk(
        store=store,
        validator=default_tiered_retention_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_retention_plan_engine(flags),
    )


def tiered_retention_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_tiered_retention_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
