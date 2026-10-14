"""Global query cost estimates: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class GlobalQueryCostEstimateStatus(StrEnum):
    """Where a global query cost estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalQueryCostEstimate:
    """One global query cost estimate, with what the planners need to act on it."""

    code: str
    name: str
    active: bool
    score: float
    row_count: int
    owner_team: str
    schema_version: int
    amount: float
    threshold: float
    unit: str
    rate: float
    status: GlobalQueryCostEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQueryCostEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalQueryCostEstimateStatus) -> bool:
        match self.status:
            case GlobalQueryCostEstimateStatus.DRAFT:
                return next_ == GlobalQueryCostEstimateStatus.CLOSED
            case GlobalQueryCostEstimateStatus.PENDING:
                return next_ == GlobalQueryCostEstimateStatus.CLOSED
            case GlobalQueryCostEstimateStatus.ACTIVE:
                return next_ == GlobalQueryCostEstimateStatus.CLOSED
            case GlobalQueryCostEstimateStatus.SUSPENDED:
                return next_ == GlobalQueryCostEstimateStatus.CLOSED
        return False

    def move_to(self, next_: GlobalQueryCostEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global query cost estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_load(self) -> float:
        return round(self.threshold + float(self.schema_version), 2)

    def copy(self) -> GlobalQueryCostEstimate:
        return GlobalQueryCostEstimate(
            code=self.code,
            name=self.name,
            active=self.active,
            score=self.score,
            row_count=self.row_count,
            owner_team=self.owner_team,
            schema_version=self.schema_version,
            amount=self.amount,
            threshold=self.threshold,
            unit=self.unit,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_query_cost_estimate(code: str, name: str) -> GlobalQueryCostEstimate:
    """Starts a global query cost estimate in status draft."""
    return GlobalQueryCostEstimate(
        code=code,
        name=name,
        active=False,
        score=0.0,
        row_count=0,
        owner_team="",
        schema_version=0,
        amount=0.0,
        threshold=0.0,
        unit="",
        rate=0.0,
        status=GlobalQueryCostEstimateStatus.DRAFT,
    )


class GlobalQueryCostEstimateRule(Protocol):
    """A rule a global query cost estimate must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQueryCostEstimate) -> list[str]: ...


@dataclass
class GlobalQueryCostEstimateAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: GlobalQueryCostEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is inconsistent"]
        return []


@dataclass
class GlobalQueryCostEstimateAmountRangeRule:
    min: float
    max: float

    def check(self, item: GlobalQueryCostEstimate) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class GlobalQueryCostEstimateRequiredUnitRule:
    message: str

    def check(self, item: GlobalQueryCostEstimate) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQueryCostEstimateRequiredNameRule:
    message: str

    def check(self, item: GlobalQueryCostEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQueryCostEstimateValidator:
    """Runs every rule of a global query cost estimate."""

    rules: list[GlobalQueryCostEstimateRule]

    def validate(self, item: GlobalQueryCostEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalQueryCostEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQueryCostEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_query_cost_estimate_validator() -> GlobalQueryCostEstimateValidator:
    return GlobalQueryCostEstimateValidator(
        rules=[GlobalQueryCostEstimateAllowedOwnerTeamRule(allowed=["adaptive"]), GlobalQueryCostEstimateAmountRangeRule(min=5.9, max=2877.0), GlobalQueryCostEstimateRequiredUnitRule(message="global query cost estimate needs a value"), GlobalQueryCostEstimateRequiredNameRule(message="global query cost estimate needs a value")],
    )


class GlobalQueryCostEstimateStore(Protocol):
    """Keeps global query cost estimates by code."""

    def find(self, code: str) -> GlobalQueryCostEstimate | None: ...

    def save(self, item: GlobalQueryCostEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalQueryCostEstimate]: ...


@dataclass
class MemoryGlobalQueryCostEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalQueryCostEstimate]
    order: list[str]

    def find(self, code: str) -> GlobalQueryCostEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalQueryCostEstimate) -> None:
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

    def list(self) -> list[GlobalQueryCostEstimate]:
        out: list[GlobalQueryCostEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_query_cost_estimate_store() -> GlobalQueryCostEstimateStore:
    return MemoryGlobalQueryCostEstimateStore(items={}, order=[])


@dataclass
class CachedGlobalQueryCostEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalQueryCostEstimateStore
    entries: dict[str, GlobalQueryCostEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalQueryCostEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalQueryCostEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalQueryCostEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalQueryCostEstimate]:
        return self.inner.list()


def new_cached_global_query_cost_estimate_store(
    inner: MemoryGlobalQueryCostEstimateStore,
    ttl: int,
    clock: Clock,
) -> GlobalQueryCostEstimateStore:
    return CachedGlobalQueryCostEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalQueryCostEstimateQuery:
    """Selects global query cost estimates. Empty fields match all."""

    owner_team: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalQueryCostEstimate) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalQueryCostEstimate]) -> list[GlobalQueryCostEstimate]:
        matched: list[GlobalQueryCostEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_query_cost_estimates(
    store: GlobalQueryCostEstimateStore,
    query: GlobalQueryCostEstimateQuery,
) -> list[GlobalQueryCostEstimate]:
    return query.apply(store.list())


class GlobalQueryCostEstimateStep(Protocol):
    """One step of the global query cost estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalQueryCostEstimate, value: float) -> float: ...


@dataclass
class RoundingGlobalQueryCostEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalQueryCostEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlobalQueryCostEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalQueryCostEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalQueryCostEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalQueryCostEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalQueryCostEstimateRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: GlobalQueryCostEstimate, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class CapGlobalQueryCostEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalQueryCostEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalQueryCostEstimateEngine:
    """Runs the global query cost estimate steps in order and keeps a trace of each."""

    steps: list[GlobalQueryCostEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalQueryCostEstimate) -> float:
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

    def evaluate_all(self, items: list[GlobalQueryCostEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_query_cost_estimate_engine(flags: Registry) -> GlobalQueryCostEstimateEngine:
    return GlobalQueryCostEstimateEngine(
        steps=[RoundingGlobalQueryCostEstimateAdjuster(step=0.25), PercentGlobalQueryCostEstimateAdjuster(percent=4.1), FlaggedGlobalQueryCostEstimateAdjuster(flags=flags, flag="global-query-cost-estimate-strict", percent=9.5), GlobalQueryCostEstimateRowCountOffsetAdjuster(weight=0.53), CapGlobalQueryCostEstimateAdjuster(cap=33425.0)],
        trace=[],
        floor=4.8,
        ceiling=32995.1,
    )


@dataclass
class GlobalQueryCostEstimateView:
    """How screens and exports show a global query cost estimate."""

    code: str
    name: str
    active: str
    score: str
    row_count_text: str
    owner_team_text: str
    schema_version_text: str
    amount: str
    threshold: str
    unit: str
    rate: str
    status_label: str


def to_global_query_cost_estimate_view(item: GlobalQueryCostEstimate) -> GlobalQueryCostEstimateView:
    return GlobalQueryCostEstimateView(
        code=truncate(item.code, 80),
        name=item.name,
        active=f"{item.active}",
        score=format(item.score, ".2f"),
        row_count_text=str(item.row_count),
        owner_team_text=item.owner_team,
        schema_version_text=str(item.schema_version),
        amount=format(item.amount, ".2f"),
        threshold=format(item.threshold, ".2f"),
        unit=item.unit,
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_query_cost_estimate_views(items: list[GlobalQueryCostEstimate]) -> list[GlobalQueryCostEstimateView]:
    views: list[GlobalQueryCostEstimateView] = []
    for item in items:
        views.append(to_global_query_cost_estimate_view(item))
    return views


def sum_global_query_cost_estimate_view(view: GlobalQueryCostEstimateView) -> float:
    parsed_score = float(view.score)
    parsed_row_count = int(view.row_count_text)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_score + float(parsed_row_count) + float(parsed_schema_version)


def global_query_cost_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def global_query_cost_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_query_cost_estimate(score: float) -> str:
    """Names the band a global query cost estimate score falls in."""
    if score < 52.2:
        return "watch"
    if score < 59.4:
        return "ok"
    return "medium"


def normalize_global_query_cost_estimate_code(code: str) -> str:
    """Puts a global query cost estimate code in its canonical GQCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GQCE-"):
        return clean
    return f"GQCE-{clean.replace(' ', '-')}"
