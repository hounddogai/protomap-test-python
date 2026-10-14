"""Global join path estimates: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class GlobalJoinPathEstimateStatus(StrEnum):
    """Where a global join path estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalJoinPathEstimate:
    """One global join path estimate, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    owner_team: str
    batch_size: int
    partition: str
    status: GlobalJoinPathEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalJoinPathEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalJoinPathEstimateStatus) -> bool:
        match self.status:
            case GlobalJoinPathEstimateStatus.REQUESTED:
                match next_:
                    case GlobalJoinPathEstimateStatus.REVOKED | GlobalJoinPathEstimateStatus.EXPIRED:
                        return True
                return False
            case GlobalJoinPathEstimateStatus.GRANTED:
                return next_ == GlobalJoinPathEstimateStatus.REVOKED or next_ == GlobalJoinPathEstimateStatus.EXPIRED
            case GlobalJoinPathEstimateStatus.REVOKED:
                match next_:
                    case GlobalJoinPathEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalJoinPathEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global join path estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global join path estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> GlobalJoinPathEstimate:
        return GlobalJoinPathEstimate(
            code=self.code,
            label=self.label,
            region=self.region,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_join_path_estimate(code: str, label: str) -> GlobalJoinPathEstimate:
    """Starts a global join path estimate in status requested."""
    return GlobalJoinPathEstimate(
        code=code,
        label=label,
        region="",
        owner_team="",
        batch_size=0,
        partition="",
        status=GlobalJoinPathEstimateStatus.REQUESTED,
    )


class GlobalJoinPathEstimateRule(Protocol):
    """A rule a global join path estimate must pass. Check returns its problems, or none."""

    def check(self, item: GlobalJoinPathEstimate) -> list[str]: ...


@dataclass
class GlobalJoinPathEstimateRegionLengthRule:
    max_length: int

    def check(self, item: GlobalJoinPathEstimate) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalJoinPathEstimateRequiredLabelRule:
    message: str

    def check(self, item: GlobalJoinPathEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalJoinPathEstimateCodePrefixRule:
    prefix: str

    def check(self, item: GlobalJoinPathEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalJoinPathEstimateRequiredOwnerTeamRule:
    message: str

    def check(self, item: GlobalJoinPathEstimate) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalJoinPathEstimateRequiredCodeRule:
    message: str

    def check(self, item: GlobalJoinPathEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalJoinPathEstimateLabelLengthRule:
    max_length: int

    def check(self, item: GlobalJoinPathEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalJoinPathEstimateValidator:
    """Runs every rule of a global join path estimate."""

    rules: list[GlobalJoinPathEstimateRule]

    def validate(self, item: GlobalJoinPathEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalJoinPathEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalJoinPathEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_join_path_estimate_validator() -> GlobalJoinPathEstimateValidator:
    return GlobalJoinPathEstimateValidator(
        rules=[GlobalJoinPathEstimateRegionLengthRule(max_length=255), GlobalJoinPathEstimateRequiredLabelRule(message="global join path estimate needs a value"), GlobalJoinPathEstimateCodePrefixRule(prefix="OPS"), GlobalJoinPathEstimateRequiredOwnerTeamRule(message="global join path estimate needs a value"), GlobalJoinPathEstimateRequiredCodeRule(message="global join path estimate needs a value"), GlobalJoinPathEstimateLabelLengthRule(max_length=64)],
    )


class GlobalJoinPathEstimateStore(Protocol):
    """Keeps global join path estimates by code."""

    def find(self, code: str) -> GlobalJoinPathEstimate | None: ...

    def save(self, item: GlobalJoinPathEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalJoinPathEstimate]: ...


@dataclass
class MemoryGlobalJoinPathEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalJoinPathEstimate]
    order: list[str]

    def find(self, code: str) -> GlobalJoinPathEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalJoinPathEstimate) -> None:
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

    def list(self) -> list[GlobalJoinPathEstimate]:
        out: list[GlobalJoinPathEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_join_path_estimate_store() -> GlobalJoinPathEstimateStore:
    return MemoryGlobalJoinPathEstimateStore(items={}, order=[])


@dataclass
class CachedGlobalJoinPathEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalJoinPathEstimateStore
    entries: dict[str, GlobalJoinPathEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalJoinPathEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalJoinPathEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalJoinPathEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalJoinPathEstimate]:
        return self.inner.list()


def new_cached_global_join_path_estimate_store(
    inner: MemoryGlobalJoinPathEstimateStore,
    ttl: int,
    clock: Clock,
) -> GlobalJoinPathEstimateStore:
    return CachedGlobalJoinPathEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalJoinPathEstimateQuery:
    """Selects global join path estimates. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalJoinPathEstimate) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalJoinPathEstimate]) -> list[GlobalJoinPathEstimate]:
        matched: list[GlobalJoinPathEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_join_path_estimates(
    store: GlobalJoinPathEstimateStore,
    query: GlobalJoinPathEstimateQuery,
) -> list[GlobalJoinPathEstimate]:
    return query.apply(store.list())


class GlobalJoinPathEstimateFactor(Protocol):
    """One step of the global join path estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalJoinPathEstimate, value: float) -> float: ...


@dataclass
class CapGlobalJoinPathEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalJoinPathEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalJoinPathEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalJoinPathEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedGlobalJoinPathEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalJoinPathEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalJoinPathEstimateBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: GlobalJoinPathEstimate, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class PercentGlobalJoinPathEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalJoinPathEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalJoinPathEstimateEngine:
    """Runs the global join path estimate steps in order and keeps a trace of each."""

    steps: list[GlobalJoinPathEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalJoinPathEstimate) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[GlobalJoinPathEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_join_path_estimate_engine(flags: Registry) -> GlobalJoinPathEstimateEngine:
    return GlobalJoinPathEstimateEngine(
        steps=[CapGlobalJoinPathEstimateAdjuster(cap=41738.0), TieredGlobalJoinPathEstimateAdjuster(bounds=[286.0, 8992.0], rates=[1.13, 0.99]), FlaggedGlobalJoinPathEstimateAdjuster(flags=flags, flag="global-join-path-estimate-regional", percent=-8.3), GlobalJoinPathEstimateBatchSizeOffsetAdjuster(weight=0.15), PercentGlobalJoinPathEstimateAdjuster(percent=-14.8)],
        trace=[],
        floor=2.0,
        ceiling=62558.7,
    )


@dataclass
class GlobalJoinPathEstimateView:
    """How screens and exports show a global join path estimate."""

    code: str
    label: str
    region: str
    owner_team: str
    batch_size: str
    partition: str
    status_label: str


def to_global_join_path_estimate_view(item: GlobalJoinPathEstimate) -> GlobalJoinPathEstimateView:
    return GlobalJoinPathEstimateView(
        code=truncate(item.code, 64),
        label=item.label,
        region=truncate(item.region, 64),
        owner_team=item.owner_team,
        batch_size=str(item.batch_size),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_global_join_path_estimate_views(items: list[GlobalJoinPathEstimate]) -> list[GlobalJoinPathEstimateView]:
    views: list[GlobalJoinPathEstimateView] = []
    for item in items:
        views.append(to_global_join_path_estimate_view(item))
    return views


def sum_global_join_path_estimate_view(view: GlobalJoinPathEstimateView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


def classify_global_join_path_estimate(score: float) -> str:
    """Names the band a global join path estimate score falls in."""
    if score < 42.3:
        return "minimal"
    if score < 43.8:
        return "ok"
    if score < 95.7:
        return "high"
    return "medium"


def global_join_path_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_join_path_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61490.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61490.0:
            break
        spent += amount
        accepted += 1
    return accepted
