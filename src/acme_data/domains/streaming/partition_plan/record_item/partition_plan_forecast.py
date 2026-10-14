"""Partition plan forecasts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PartitionPlanForecastStatus(StrEnum):
    """Where a partition plan forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PartitionPlanForecast:
    """One partition plan forecast, with what the planners need to act on it."""

    code: str
    name: str
    owner_team: str
    threshold: float
    external_ref: str
    rate: float
    sequence: int
    sample_rate: float
    status: PartitionPlanForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanForecastStatus) -> bool:
        match self.status:
            case PartitionPlanForecastStatus.PLANNED:
                return next_ == PartitionPlanForecastStatus.IN_PROGRESS or next_ == PartitionPlanForecastStatus.COMPLETED
            case PartitionPlanForecastStatus.SCHEDULED:
                return next_ == PartitionPlanForecastStatus.COMPLETED or next_ == PartitionPlanForecastStatus.CANCELLED
            case PartitionPlanForecastStatus.IN_PROGRESS:
                return next_ == PartitionPlanForecastStatus.CANCELLED
            case PartitionPlanForecastStatus.COMPLETED:
                match next_:
                    case PartitionPlanForecastStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'partition plan forecast'} {self.code}"

    def net_load(self) -> float:
        return round(self.threshold - float(self.sequence), 2)

    def copy(self) -> PartitionPlanForecast:
        return PartitionPlanForecast(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            threshold=self.threshold,
            external_ref=self.external_ref,
            rate=self.rate,
            sequence=self.sequence,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_partition_plan_forecast(code: str, name: str) -> PartitionPlanForecast:
    """Starts a partition plan forecast in status planned."""
    return PartitionPlanForecast(
        code=code,
        name=name,
        owner_team="",
        threshold=0.0,
        external_ref="",
        rate=0.0,
        sequence=0,
        sample_rate=0.0,
        status=PartitionPlanForecastStatus.PLANNED,
    )


class PartitionPlanForecastRule(Protocol):
    """A rule a partition plan forecast must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanForecast) -> list[str]: ...


@dataclass
class PartitionPlanForecastRequiredExternalRefRule:
    message: str

    def check(self, item: PartitionPlanForecast) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanForecastCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanForecastRequiredNameRule:
    message: str

    def check(self, item: PartitionPlanForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanForecastRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanForecastNameLengthRule:
    max_length: int

    def check(self, item: PartitionPlanForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanForecastThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanForecast) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanForecastValidator:
    """Runs every rule of a partition plan forecast."""

    rules: list[PartitionPlanForecastRule]

    def validate(self, item: PartitionPlanForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_forecast_validator() -> PartitionPlanForecastValidator:
    return PartitionPlanForecastValidator(
        rules=[PartitionPlanForecastRequiredExternalRefRule(message="partition plan forecast needs this field"), PartitionPlanForecastCodePrefixRule(prefix="Q"), PartitionPlanForecastRequiredNameRule(message="partition plan forecast needs a value"), PartitionPlanForecastRequiredCodeRule(message="partition plan forecast needs a value"), PartitionPlanForecastNameLengthRule(max_length=86400), PartitionPlanForecastThresholdRangeRule(min=5.5, max=2081.5)],
    )


class PartitionPlanForecastStore(Protocol):
    """Keeps partition plan forecasts by code."""

    def find(self, code: str) -> PartitionPlanForecast | None: ...

    def save(self, item: PartitionPlanForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanForecast]: ...


@dataclass
class MemoryPartitionPlanForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanForecast]
    order: list[str]

    def find(self, code: str) -> PartitionPlanForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanForecast) -> None:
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

    def list(self) -> list[PartitionPlanForecast]:
        out: list[PartitionPlanForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_forecast_store() -> PartitionPlanForecastStore:
    return MemoryPartitionPlanForecastStore(items={}, order=[])


@dataclass
class CachedPartitionPlanForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanForecastStore
    entries: dict[str, PartitionPlanForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanForecast]:
        return self.inner.list()


def new_cached_partition_plan_forecast_store(
    inner: MemoryPartitionPlanForecastStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanForecastStore:
    return CachedPartitionPlanForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanForecastQuery:
    """Selects partition plan forecasts. Empty fields match all."""

    owner_team: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanForecast) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanForecast]) -> list[PartitionPlanForecast]:
        matched: list[PartitionPlanForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_forecasts(
    store: PartitionPlanForecastStore,
    query: PartitionPlanForecastQuery,
) -> list[PartitionPlanForecast]:
    return query.apply(store.list())


class PartitionPlanForecastFactor(Protocol):
    """One step of the partition plan forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanForecast, value: float) -> float: ...


@dataclass
class RoundingPartitionPlanForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPartitionPlanForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPartitionPlanForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPartitionPlanForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamPartitionPlanForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: PartitionPlanForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PartitionPlanForecastEngine:
    """Runs the partition plan forecast steps in order and keeps a trace of each."""

    steps: list[PartitionPlanForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PartitionPlanForecast) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[PartitionPlanForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_partition_plan_forecast_engine() -> PartitionPlanForecastEngine:
    return PartitionPlanForecastEngine(
        steps=[RoundingPartitionPlanForecastAdjuster(step=5.0), CapPartitionPlanForecastAdjuster(cap=32715.0), MinimumPartitionPlanForecastAdjuster(minimum=42.5), TieredPartitionPlanForecastAdjuster(bounds=[249.0, 965.0, 6737.0], rates=[1.02, 0.97, 0.97]), OwnerTeamPartitionPlanForecastAdjuster(factors={"east": 1.09, "retail": 0.87})],
        trace=[],
        floor=4.5,
        ceiling=39489.3,
    )


@dataclass
class PartitionPlanForecastDesk:
    """Moves partition plan forecasts through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanForecastStore
    validator: PartitionPlanForecastValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanForecastStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanForecastStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan forecast {code} not found")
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


def new_partition_plan_forecast_desk(store: PartitionPlanForecastStore, clock: Clock) -> PartitionPlanForecastDesk:
    return PartitionPlanForecastDesk(
        store=store,
        validator=default_partition_plan_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_forecast_engine(),
    )


def normalize_partition_plan_forecast_code(code: str) -> str:
    """Puts a partition plan forecast code in its canonical PPF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPF-"):
        return clean
    return f"PPF-{clean.replace(' ', '-')}"


def partition_plan_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
