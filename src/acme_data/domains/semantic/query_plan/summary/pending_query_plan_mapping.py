"""Pending query plan mappings: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingQueryPlanMappingStatus(StrEnum):
    """Where a pending query plan mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingQueryPlanMapping:
    """One pending query plan mapping, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    schema_version: int
    job_id: str
    drift: float
    status: PendingQueryPlanMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryPlanMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingQueryPlanMappingStatus) -> bool:
        match self.status:
            case PendingQueryPlanMappingStatus.PROPOSED:
                match next_:
                    case PendingQueryPlanMappingStatus.APPROVED:
                        return True
                return False
            case PendingQueryPlanMappingStatus.APPROVED:
                match next_:
                    case PendingQueryPlanMappingStatus.REJECTED | PendingQueryPlanMappingStatus.WITHDRAWN:
                        return True
                return False
            case PendingQueryPlanMappingStatus.REJECTED:
                match next_:
                    case PendingQueryPlanMappingStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingQueryPlanMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query plan mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'pending query plan mapping'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.schema_version) - self.drift, 2)

    def copy(self) -> PendingQueryPlanMapping:
        return PendingQueryPlanMapping(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            job_id=self.job_id,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_query_plan_mapping(code: str, label: str) -> PendingQueryPlanMapping:
    """Starts a pending query plan mapping in status proposed."""
    return PendingQueryPlanMapping(
        code=code,
        label=label,
        owner_id="",
        schema_version=0,
        job_id="",
        drift=0.0,
        status=PendingQueryPlanMappingStatus.PROPOSED,
    )


class PendingQueryPlanMappingRule(Protocol):
    """A rule a pending query plan mapping must pass. Check returns its problems, or none."""

    def check(self, item: PendingQueryPlanMapping) -> list[str]: ...


@dataclass
class PendingQueryPlanMappingJobIdLengthRule:
    max_length: int

    def check(self, item: PendingQueryPlanMapping) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryPlanMappingRequiredJobIdRule:
    message: str

    def check(self, item: PendingQueryPlanMapping) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanMappingCodePrefixRule:
    prefix: str

    def check(self, item: PendingQueryPlanMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingQueryPlanMappingDriftRangeRule:
    min: float
    max: float

    def check(self, item: PendingQueryPlanMapping) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class PendingQueryPlanMappingValidator:
    """Runs every rule of a pending query plan mapping."""

    rules: list[PendingQueryPlanMappingRule]

    def validate(self, item: PendingQueryPlanMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingQueryPlanMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQueryPlanMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_query_plan_mapping_validator() -> PendingQueryPlanMappingValidator:
    return PendingQueryPlanMappingValidator(
        rules=[PendingQueryPlanMappingJobIdLengthRule(max_length=64), PendingQueryPlanMappingRequiredJobIdRule(message="pending query plan mapping needs an entry"), PendingQueryPlanMappingCodePrefixRule(prefix="ACM"), PendingQueryPlanMappingDriftRangeRule(min=7.0, max=2839.1)],
    )


class PendingQueryPlanMappingStore(Protocol):
    """Keeps pending query plan mappings by code."""

    def find(self, code: str) -> PendingQueryPlanMapping | None: ...

    def save(self, item: PendingQueryPlanMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryPlanMapping]: ...


@dataclass
class MemoryPendingQueryPlanMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryPlanMapping]
    order: list[str]

    def find(self, code: str) -> PendingQueryPlanMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryPlanMapping) -> None:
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

    def list(self) -> list[PendingQueryPlanMapping]:
        out: list[PendingQueryPlanMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_plan_mapping_store() -> PendingQueryPlanMappingStore:
    return MemoryPendingQueryPlanMappingStore(items={}, order=[])


@dataclass
class CachedPendingQueryPlanMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryPlanMappingStore
    entries: dict[str, PendingQueryPlanMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryPlanMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryPlanMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryPlanMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryPlanMapping]:
        return self.inner.list()


def new_cached_pending_query_plan_mapping_store(
    inner: MemoryPendingQueryPlanMappingStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryPlanMappingStore:
    return CachedPendingQueryPlanMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryPlanMappingQuery:
    """Selects pending query plan mappings. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryPlanMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryPlanMapping]) -> list[PendingQueryPlanMapping]:
        matched: list[PendingQueryPlanMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_plan_mappings(
    store: PendingQueryPlanMappingStore,
    query: PendingQueryPlanMappingQuery,
) -> list[PendingQueryPlanMapping]:
    return query.apply(store.list())


class PendingQueryPlanMappingAdjuster(Protocol):
    """One step of the pending query plan mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQueryPlanMapping, value: float) -> float: ...


@dataclass
class LabelPendingQueryPlanMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingQueryPlanMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPendingQueryPlanMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingQueryPlanMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingQueryPlanMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingQueryPlanMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingQueryPlanMappingDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: PendingQueryPlanMapping, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class MinimumPendingQueryPlanMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingQueryPlanMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingQueryPlanMappingEngine:
    """Runs the pending query plan mapping steps in order and keeps a trace of each."""

    steps: list[PendingQueryPlanMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingQueryPlanMapping) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[PendingQueryPlanMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_query_plan_mapping_engine() -> PendingQueryPlanMappingEngine:
    return PendingQueryPlanMappingEngine(
        steps=[LabelPendingQueryPlanMappingAdjuster(factors={"north": 1.06, "retail": 1.08, "west": 1.29}), TieredPendingQueryPlanMappingAdjuster(bounds=[369.0, 395.0, 2618.0], rates=[1.09, 0.89, 0.95]), RoundingPendingQueryPlanMappingAdjuster(step=1.0), PendingQueryPlanMappingDriftOffsetAdjuster(weight=1.63), MinimumPendingQueryPlanMappingAdjuster(minimum=19.9)],
        trace=[],
        floor=0.5,
        ceiling=38415.0,
    )


@dataclass
class PendingQueryPlanMappingView:
    """How screens and exports show a pending query plan mapping."""

    code: str
    label: str
    owner_id: str
    schema_version_text: str
    job_id: str
    drift: str
    status_label: str


def to_pending_query_plan_mapping_view(item: PendingQueryPlanMapping) -> PendingQueryPlanMappingView:
    return PendingQueryPlanMappingView(
        code=item.code,
        label=truncate(item.label, 40),
        owner_id=item.owner_id,
        schema_version_text=str(item.schema_version),
        job_id=item.job_id,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_query_plan_mapping_views(items: list[PendingQueryPlanMapping]) -> list[PendingQueryPlanMappingView]:
    views: list[PendingQueryPlanMappingView] = []
    for item in items:
        views.append(to_pending_query_plan_mapping_view(item))
    return views


def sum_pending_query_plan_mapping_view(view: PendingQueryPlanMappingView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_drift = float(view.drift)
    return float(parsed_schema_version) + parsed_drift


def probe_pending_query_plan_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-query-plan-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_query_plan_mapping(score: float) -> str:
    """Names the band a pending query plan mapping score falls in."""
    if score < 20.0:
        return "watch"
    if score < 43.7:
        return "high"
    if score < 88.4:
        return "ok"
    if score < 98.7:
        return "elevated"
    return "critical"
