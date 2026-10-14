"""Pending query plan forecasts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class PendingQueryPlanForecastStatus(StrEnum):
    """Where a pending query plan forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingQueryPlanForecast:
    """The record of a pending query plan forecast and its current status."""

    code: str
    name: str
    checksum: str
    approved: bool
    row_count: int
    category: str
    dataset_id: str
    title: str
    maximum: float
    timezone: str
    revision: int
    status: PendingQueryPlanForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryPlanForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingQueryPlanForecastStatus) -> bool:
        match self.status:
            case PendingQueryPlanForecastStatus.OPEN:
                return next_ == PendingQueryPlanForecastStatus.REOPENED
            case PendingQueryPlanForecastStatus.IN_REVIEW:
                return next_ == PendingQueryPlanForecastStatus.ARCHIVED
            case PendingQueryPlanForecastStatus.RESOLVED:
                match next_:
                    case PendingQueryPlanForecastStatus.REOPENED | PendingQueryPlanForecastStatus.ARCHIVED:
                        return True
                return False
            case PendingQueryPlanForecastStatus.REOPENED:
                match next_:
                    case PendingQueryPlanForecastStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingQueryPlanForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query plan forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'pending query plan forecast'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.revision) - float(self.row_count), 2)

    def copy(self) -> PendingQueryPlanForecast:
        return PendingQueryPlanForecast(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            approved=self.approved,
            row_count=self.row_count,
            category=self.category,
            dataset_id=self.dataset_id,
            title=self.title,
            maximum=self.maximum,
            timezone=self.timezone,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_pending_query_plan_forecast(code: str, name: str) -> PendingQueryPlanForecast:
    """Starts a pending query plan forecast in status open."""
    return PendingQueryPlanForecast(
        code=code,
        name=name,
        checksum="",
        approved=False,
        row_count=0,
        category="",
        dataset_id="",
        title="",
        maximum=0.0,
        timezone="",
        revision=0,
        status=PendingQueryPlanForecastStatus.OPEN,
    )


class PendingQueryPlanForecastRule(Protocol):
    """A rule a pending query plan forecast must pass. Check returns its problems, or none."""

    def check(self, item: PendingQueryPlanForecast) -> list[str]: ...


@dataclass
class PendingQueryPlanForecastNameLengthRule:
    max_length: int

    def check(self, item: PendingQueryPlanForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryPlanForecastRequiredCategoryRule:
    message: str

    def check(self, item: PendingQueryPlanForecast) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanForecastAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: PendingQueryPlanForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is too long"]
        return []


@dataclass
class PendingQueryPlanForecastCategoryLengthRule:
    max_length: int

    def check(self, item: PendingQueryPlanForecast) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryPlanForecastRequiredChecksumRule:
    message: str

    def check(self, item: PendingQueryPlanForecast) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanForecastRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PendingQueryPlanForecast) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingQueryPlanForecastValidator:
    """Runs every rule of a pending query plan forecast."""

    rules: list[PendingQueryPlanForecastRule]

    def validate(self, item: PendingQueryPlanForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingQueryPlanForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQueryPlanForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_query_plan_forecast_validator() -> PendingQueryPlanForecastValidator:
    return PendingQueryPlanForecastValidator(
        rules=[PendingQueryPlanForecastNameLengthRule(max_length=255), PendingQueryPlanForecastRequiredCategoryRule(message="pending query plan forecast needs an entry"), PendingQueryPlanForecastAllowedTimezoneRule(allowed=["default"]), PendingQueryPlanForecastCategoryLengthRule(max_length=80), PendingQueryPlanForecastRequiredChecksumRule(message="pending query plan forecast needs this field"), PendingQueryPlanForecastRowCountRangeRule(min=64, max=1000)],
    )


class PendingQueryPlanForecastStore(Protocol):
    """Keeps pending query plan forecasts by code."""

    def find(self, code: str) -> PendingQueryPlanForecast | None: ...

    def save(self, item: PendingQueryPlanForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryPlanForecast]: ...


@dataclass
class MemoryPendingQueryPlanForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryPlanForecast]
    order: list[str]

    def find(self, code: str) -> PendingQueryPlanForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryPlanForecast) -> None:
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

    def list(self) -> list[PendingQueryPlanForecast]:
        out: list[PendingQueryPlanForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_plan_forecast_store() -> PendingQueryPlanForecastStore:
    return MemoryPendingQueryPlanForecastStore(items={}, order=[])


@dataclass
class CachedPendingQueryPlanForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryPlanForecastStore
    entries: dict[str, PendingQueryPlanForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryPlanForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryPlanForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryPlanForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryPlanForecast]:
        return self.inner.list()


def new_cached_pending_query_plan_forecast_store(
    inner: MemoryPendingQueryPlanForecastStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryPlanForecastStore:
    return CachedPendingQueryPlanForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryPlanForecastQuery:
    """Selects pending query plan forecasts. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryPlanForecast) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryPlanForecast]) -> list[PendingQueryPlanForecast]:
        matched: list[PendingQueryPlanForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_plan_forecasts(
    store: PendingQueryPlanForecastStore,
    query: PendingQueryPlanForecastQuery,
) -> list[PendingQueryPlanForecast]:
    return query.apply(store.list())


class PendingQueryPlanForecastAdjuster(Protocol):
    """One step of the pending query plan forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQueryPlanForecast, value: float) -> float: ...


@dataclass
class PendingQueryPlanForecastRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: PendingQueryPlanForecast, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CategoryPendingQueryPlanForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PendingQueryPlanForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPendingQueryPlanForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingQueryPlanForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingQueryPlanForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingQueryPlanForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingQueryPlanForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingQueryPlanForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingQueryPlanForecastEngine:
    """Runs the pending query plan forecast steps in order and keeps a trace of each."""

    steps: list[PendingQueryPlanForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingQueryPlanForecast) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[PendingQueryPlanForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_query_plan_forecast_engine(flags: Registry) -> PendingQueryPlanForecastEngine:
    return PendingQueryPlanForecastEngine(
        steps=[PendingQueryPlanForecastRevisionOffsetAdjuster(weight=1.4), CategoryPendingQueryPlanForecastAdjuster(factors={"online": 1.02, "south": 1.07}), PercentPendingQueryPlanForecastAdjuster(percent=-10.0), CapPendingQueryPlanForecastAdjuster(cap=14641.0), FlaggedPendingQueryPlanForecastAdjuster(flags=flags, flag="pending-query-plan-forecast-strict", percent=-5.8)],
        trace=[],
        floor=0.4,
        ceiling=21093.5,
    )


@dataclass
class PendingQueryPlanForecastWorkflow:
    """Moves pending query plan forecasts through their life cycle and keeps a journal of what it did."""

    store: PendingQueryPlanForecastStore
    validator: PendingQueryPlanForecastValidator
    clock: Clock
    journal: list[str]
    engine: PendingQueryPlanForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingQueryPlanForecastStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingQueryPlanForecastStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan forecast {code} not found")
        result = self.engine.price(item)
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


def new_pending_query_plan_forecast_workflow(
    store: PendingQueryPlanForecastStore,
    clock: Clock,
    flags: Registry,
) -> PendingQueryPlanForecastWorkflow:
    return PendingQueryPlanForecastWorkflow(
        store=store,
        validator=default_pending_query_plan_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_query_plan_forecast_engine(flags),
    )


def normalize_pending_query_plan_forecast_code(code: str) -> str:
    """Puts a pending query plan forecast code in its canonical PQPF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PQPF-"):
        return clean
    return f"PQPF-{clean.replace(' ', '-')}"


def pending_query_plan_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
