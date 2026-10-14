"""Global warehouse credit forecasts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalWarehouseCreditForecastStatus(StrEnum):
    """Where a global warehouse credit forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalWarehouseCreditForecast:
    """One global warehouse credit forecast, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    unit: str
    description: str
    retries: int
    status: GlobalWarehouseCreditForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalWarehouseCreditForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalWarehouseCreditForecastStatus) -> bool:
        match self.status:
            case GlobalWarehouseCreditForecastStatus.NEW:
                match next_:
                    case GlobalWarehouseCreditForecastStatus.QUEUED | GlobalWarehouseCreditForecastStatus.FAILED:
                        return True
                return False
            case GlobalWarehouseCreditForecastStatus.QUEUED:
                match next_:
                    case GlobalWarehouseCreditForecastStatus.DONE:
                        return True
                return False
            case GlobalWarehouseCreditForecastStatus.RUNNING:
                return next_ == GlobalWarehouseCreditForecastStatus.FAILED
            case GlobalWarehouseCreditForecastStatus.DONE:
                return next_ == GlobalWarehouseCreditForecastStatus.FAILED
        return False

    def move_to(self, next_: GlobalWarehouseCreditForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global warehouse credit forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'global warehouse credit forecast'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.retries) + float(self.version), 2)

    def copy(self) -> GlobalWarehouseCreditForecast:
        return GlobalWarehouseCreditForecast(
            code=self.code,
            label=self.label,
            version=self.version,
            unit=self.unit,
            description=self.description,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_warehouse_credit_forecast(code: str, label: str) -> GlobalWarehouseCreditForecast:
    """Starts a global warehouse credit forecast in status new."""
    return GlobalWarehouseCreditForecast(
        code=code,
        label=label,
        version=0,
        unit="",
        description="",
        retries=0,
        status=GlobalWarehouseCreditForecastStatus.NEW,
    )


class GlobalWarehouseCreditForecastRule(Protocol):
    """A rule a global warehouse credit forecast must pass. Check returns its problems, or none."""

    def check(self, item: GlobalWarehouseCreditForecast) -> list[str]: ...


@dataclass
class GlobalWarehouseCreditForecastRetriesRangeRule:
    min: int
    max: int

    def check(self, item: GlobalWarehouseCreditForecast) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class GlobalWarehouseCreditForecastVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalWarehouseCreditForecast) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalWarehouseCreditForecastCodePrefixRule:
    prefix: str

    def check(self, item: GlobalWarehouseCreditForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalWarehouseCreditForecastValidator:
    """Runs every rule of a global warehouse credit forecast."""

    rules: list[GlobalWarehouseCreditForecastRule]

    def validate(self, item: GlobalWarehouseCreditForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalWarehouseCreditForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalWarehouseCreditForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_warehouse_credit_forecast_validator() -> GlobalWarehouseCreditForecastValidator:
    return GlobalWarehouseCreditForecastValidator(
        rules=[GlobalWarehouseCreditForecastRetriesRangeRule(min=255, max=86400), GlobalWarehouseCreditForecastVersionRangeRule(min=64, max=80), GlobalWarehouseCreditForecastCodePrefixRule(prefix="Q")],
    )


class GlobalWarehouseCreditForecastStore(Protocol):
    """Keeps global warehouse credit forecasts by code."""

    def find(self, code: str) -> GlobalWarehouseCreditForecast | None: ...

    def save(self, item: GlobalWarehouseCreditForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalWarehouseCreditForecast]: ...


@dataclass
class MemoryGlobalWarehouseCreditForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalWarehouseCreditForecast]
    order: list[str]

    def find(self, code: str) -> GlobalWarehouseCreditForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalWarehouseCreditForecast) -> None:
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

    def list(self) -> list[GlobalWarehouseCreditForecast]:
        out: list[GlobalWarehouseCreditForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_warehouse_credit_forecast_store() -> GlobalWarehouseCreditForecastStore:
    return MemoryGlobalWarehouseCreditForecastStore(items={}, order=[])


@dataclass
class CachedGlobalWarehouseCreditForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalWarehouseCreditForecastStore
    entries: dict[str, GlobalWarehouseCreditForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalWarehouseCreditForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalWarehouseCreditForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalWarehouseCreditForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalWarehouseCreditForecast]:
        return self.inner.list()


def new_cached_global_warehouse_credit_forecast_store(
    inner: MemoryGlobalWarehouseCreditForecastStore,
    ttl: int,
    clock: Clock,
) -> GlobalWarehouseCreditForecastStore:
    return CachedGlobalWarehouseCreditForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalWarehouseCreditForecastQuery:
    """Selects global warehouse credit forecasts. Empty fields match all."""

    unit: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalWarehouseCreditForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalWarehouseCreditForecast]) -> list[GlobalWarehouseCreditForecast]:
        matched: list[GlobalWarehouseCreditForecast] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_warehouse_credit_forecasts(
    store: GlobalWarehouseCreditForecastStore,
    query: GlobalWarehouseCreditForecastQuery,
) -> list[GlobalWarehouseCreditForecast]:
    return query.apply(store.list())


class GlobalWarehouseCreditForecastAdjuster(Protocol):
    """One step of the global warehouse credit forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalWarehouseCreditForecast, value: float) -> float: ...


@dataclass
class GlobalWarehouseCreditForecastRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: GlobalWarehouseCreditForecast, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class PercentGlobalWarehouseCreditForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalWarehouseCreditForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalWarehouseCreditForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalWarehouseCreditForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingGlobalWarehouseCreditForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalWarehouseCreditForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalWarehouseCreditForecastEngine:
    """Runs the global warehouse credit forecast steps in order and keeps a trace of each."""

    steps: list[GlobalWarehouseCreditForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalWarehouseCreditForecast) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[GlobalWarehouseCreditForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_warehouse_credit_forecast_engine() -> GlobalWarehouseCreditForecastEngine:
    return GlobalWarehouseCreditForecastEngine(
        steps=[GlobalWarehouseCreditForecastRetriesOffsetAdjuster(weight=0.74), PercentGlobalWarehouseCreditForecastAdjuster(percent=-19.2), CapGlobalWarehouseCreditForecastAdjuster(cap=33700.0), RoundingGlobalWarehouseCreditForecastAdjuster(step=0.25)],
        trace=[],
        floor=0.9,
        ceiling=46565.9,
    )


@dataclass
class GlobalWarehouseCreditForecastView:
    """How screens and exports show a global warehouse credit forecast."""

    code: str
    label_text: str
    version: str
    unit: str
    description: str
    retries: str
    status_label: str


def to_global_warehouse_credit_forecast_view(
    item: GlobalWarehouseCreditForecast,
) -> GlobalWarehouseCreditForecastView:
    return GlobalWarehouseCreditForecastView(
        code=item.code,
        label_text=item.label,
        version=str(item.version),
        unit=item.unit,
        description=item.description,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_global_warehouse_credit_forecast_views(
    items: list[GlobalWarehouseCreditForecast],
) -> list[GlobalWarehouseCreditForecastView]:
    views: list[GlobalWarehouseCreditForecastView] = []
    for item in items:
        views.append(to_global_warehouse_credit_forecast_view(item))
    return views


def sum_global_warehouse_credit_forecast_view(view: GlobalWarehouseCreditForecastView) -> float:
    parsed_version = int(view.version)
    parsed_retries = int(view.retries)
    return float(parsed_version) + float(parsed_retries)


def classify_global_warehouse_credit_forecast(score: float) -> str:
    """Names the band a global warehouse credit forecast score falls in."""
    if score < 34.1:
        return "elevated"
    if score < 47.7:
        return "critical"
    if score < 66.1:
        return "minimal"
    if score < 97.3:
        return "medium"
    return "watch"


def probe_global_warehouse_credit_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-warehouse-credit-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
