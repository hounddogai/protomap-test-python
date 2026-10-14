"""Seasonal incident plans: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalIncidentPlanStatus(StrEnum):
    """Where a seasonal incident plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalIncidentPlan:
    """A seasonal incident plan as the incident team keeps it."""

    code: str
    title: str
    floor_value: float
    batch_size: int
    amount: float
    margin: float
    drift: float
    source: str
    owner_team: str
    status: SeasonalIncidentPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalIncidentPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalIncidentPlanStatus) -> bool:
        match self.status:
            case SeasonalIncidentPlanStatus.REQUESTED:
                match next_:
                    case SeasonalIncidentPlanStatus.REVOKED:
                        return True
                return False
            case SeasonalIncidentPlanStatus.GRANTED:
                match next_:
                    case SeasonalIncidentPlanStatus.REVOKED | SeasonalIncidentPlanStatus.EXPIRED:
                        return True
                return False
            case SeasonalIncidentPlanStatus.REVOKED:
                return next_ == SeasonalIncidentPlanStatus.EXPIRED
        return False

    def move_to(self, next_: SeasonalIncidentPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal incident plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal incident plan'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.batch_size) * self.margin, 2)

    def copy(self) -> SeasonalIncidentPlan:
        return SeasonalIncidentPlan(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            batch_size=self.batch_size,
            amount=self.amount,
            margin=self.margin,
            drift=self.drift,
            source=self.source,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_incident_plan(code: str, title: str) -> SeasonalIncidentPlan:
    """Starts a seasonal incident plan in status requested."""
    return SeasonalIncidentPlan(
        code=code,
        title=title,
        floor_value=0.0,
        batch_size=0,
        amount=0.0,
        margin=0.0,
        drift=0.0,
        source="",
        owner_team="",
        status=SeasonalIncidentPlanStatus.REQUESTED,
    )


class SeasonalIncidentPlanRule(Protocol):
    """A rule a seasonal incident plan must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalIncidentPlan) -> list[str]: ...


@dataclass
class SeasonalIncidentPlanTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalIncidentPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalIncidentPlanRequiredCodeRule:
    message: str

    def check(self, item: SeasonalIncidentPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalIncidentPlanFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalIncidentPlan) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalIncidentPlanRequiredTitleRule:
    message: str

    def check(self, item: SeasonalIncidentPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalIncidentPlanMarginRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalIncidentPlan) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class SeasonalIncidentPlanCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalIncidentPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalIncidentPlanValidator:
    """Runs every rule of a seasonal incident plan."""

    rules: list[SeasonalIncidentPlanRule]

    def validate(self, item: SeasonalIncidentPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalIncidentPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalIncidentPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_incident_plan_validator() -> SeasonalIncidentPlanValidator:
    return SeasonalIncidentPlanValidator(
        rules=[SeasonalIncidentPlanTitleLengthRule(max_length=255), SeasonalIncidentPlanRequiredCodeRule(message="seasonal incident plan needs this field"), SeasonalIncidentPlanFloorValueRangeRule(min=6.2, max=2979.2), SeasonalIncidentPlanRequiredTitleRule(message="seasonal incident plan needs a value"), SeasonalIncidentPlanMarginRangeRule(min=0.1, max=3581.6), SeasonalIncidentPlanCodeLengthRule(max_length=1000)],
    )


class SeasonalIncidentPlanStore(Protocol):
    """Keeps seasonal incident plans by code."""

    def find(self, code: str) -> SeasonalIncidentPlan | None: ...

    def save(self, item: SeasonalIncidentPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalIncidentPlan]: ...


@dataclass
class MemorySeasonalIncidentPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalIncidentPlan]
    order: list[str]

    def find(self, code: str) -> SeasonalIncidentPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalIncidentPlan) -> None:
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

    def list(self) -> list[SeasonalIncidentPlan]:
        out: list[SeasonalIncidentPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_incident_plan_store() -> SeasonalIncidentPlanStore:
    return MemorySeasonalIncidentPlanStore(items={}, order=[])


@dataclass
class CachedSeasonalIncidentPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalIncidentPlanStore
    entries: dict[str, SeasonalIncidentPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalIncidentPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalIncidentPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalIncidentPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalIncidentPlan]:
        return self.inner.list()


def new_cached_seasonal_incident_plan_store(
    inner: MemorySeasonalIncidentPlanStore,
    ttl: int,
    clock: Clock,
) -> SeasonalIncidentPlanStore:
    return CachedSeasonalIncidentPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalIncidentPlanQuery:
    """Selects seasonal incident plans. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalIncidentPlan) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalIncidentPlan]) -> list[SeasonalIncidentPlan]:
        matched: list[SeasonalIncidentPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_incident_plans(
    store: SeasonalIncidentPlanStore,
    query: SeasonalIncidentPlanQuery,
) -> list[SeasonalIncidentPlan]:
    return query.apply(store.list())


class SeasonalIncidentPlanFactor(Protocol):
    """One step of the seasonal incident plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalIncidentPlan, value: float) -> float: ...


@dataclass
class SeasonalIncidentPlanMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: SeasonalIncidentPlan, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class PercentSeasonalIncidentPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalIncidentPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalIncidentPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalIncidentPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalIncidentPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalIncidentPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalIncidentPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalIncidentPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalIncidentPlanEngine:
    """Runs the seasonal incident plan steps in order and keeps a trace of each."""

    steps: list[SeasonalIncidentPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalIncidentPlan) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[SeasonalIncidentPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_incident_plan_engine() -> SeasonalIncidentPlanEngine:
    return SeasonalIncidentPlanEngine(
        steps=[SeasonalIncidentPlanMarginOffsetAdjuster(weight=0.72), PercentSeasonalIncidentPlanAdjuster(percent=-13.1), TieredSeasonalIncidentPlanAdjuster(bounds=[3064.0, 5139.0, 9078.0, 9595.0], rates=[1.05, 1.1, 0.87, 1.01]), MinimumSeasonalIncidentPlanAdjuster(minimum=44.3), CapSeasonalIncidentPlanAdjuster(cap=41181.0)],
        trace=[],
        floor=3.7,
        ceiling=69490.6,
    )


def probe_seasonal_incident_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-incident-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_seasonal_incident_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_incident_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98710.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98710.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_incident_plan(score: float) -> str:
    """Names the band a seasonal incident plan score falls in."""
    if score < 23.6:
        return "low"
    if score < 44.8:
        return "elevated"
    return "high"
