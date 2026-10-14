"""Topic forecasts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TopicForecastStatus(StrEnum):
    """Where a topic forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TopicForecast:
    """A topic forecast as the topic team keeps it."""

    code: str
    name: str
    tags: list[str]
    limit: int
    channel: str
    cost: float
    dataset_id: str
    retries: int
    feature_name: str
    row_count: int
    status: TopicForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TopicForecastStatus) -> bool:
        match self.status:
            case TopicForecastStatus.CREATED:
                return next_ == TopicForecastStatus.VALIDATED
            case TopicForecastStatus.VALIDATED:
                match next_:
                    case TopicForecastStatus.PUBLISHED | TopicForecastStatus.RETIRED:
                        return True
                return False
            case TopicForecastStatus.PUBLISHED:
                return next_ == TopicForecastStatus.RETIRED
        return False

    def move_to(self, next_: TopicForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(float(self.limit) + self.cost, 2)

    def copy(self) -> TopicForecast:
        return TopicForecast(
            code=self.code,
            name=self.name,
            tags=self.tags,
            limit=self.limit,
            channel=self.channel,
            cost=self.cost,
            dataset_id=self.dataset_id,
            retries=self.retries,
            feature_name=self.feature_name,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_topic_forecast(code: str, name: str) -> TopicForecast:
    """Starts a topic forecast in status created."""
    return TopicForecast(
        code=code,
        name=name,
        tags=[],
        limit=0,
        channel="",
        cost=0.0,
        dataset_id="",
        retries=0,
        feature_name="",
        row_count=0,
        status=TopicForecastStatus.CREATED,
    )


class TopicForecastRule(Protocol):
    """A rule a topic forecast must pass. Check returns its problems, or none."""

    def check(self, item: TopicForecast) -> list[str]: ...


@dataclass
class TopicForecastLimitRangeRule:
    min: int
    max: int

    def check(self, item: TopicForecast) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class TopicForecastDatasetIdLengthRule:
    max_length: int

    def check(self, item: TopicForecast) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicForecastCostRangeRule:
    min: float
    max: float

    def check(self, item: TopicForecast) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class TopicForecastRetriesRangeRule:
    min: int
    max: int

    def check(self, item: TopicForecast) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class TopicForecastRequiredCodeRule:
    message: str

    def check(self, item: TopicForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicForecastRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TopicForecast) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicForecastValidator:
    """Runs every rule of a topic forecast."""

    rules: list[TopicForecastRule]

    def validate(self, item: TopicForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_forecast_validator() -> TopicForecastValidator:
    return TopicForecastValidator(
        rules=[TopicForecastLimitRangeRule(min=120, max=120), TopicForecastDatasetIdLengthRule(max_length=255), TopicForecastCostRangeRule(min=1.3, max=397.3), TopicForecastRetriesRangeRule(min=32, max=86400), TopicForecastRequiredCodeRule(message="topic forecast needs this field"), TopicForecastRowCountRangeRule(min=32, max=86400)],
    )


class TopicForecastStore(Protocol):
    """Keeps topic forecasts by code."""

    def find(self, code: str) -> TopicForecast | None: ...

    def save(self, item: TopicForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicForecast]: ...


@dataclass
class MemoryTopicForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicForecast]
    order: list[str]

    def find(self, code: str) -> TopicForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicForecast) -> None:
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

    def list(self) -> list[TopicForecast]:
        out: list[TopicForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_forecast_store() -> TopicForecastStore:
    return MemoryTopicForecastStore(items={}, order=[])


@dataclass
class CachedTopicForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicForecastStore
    entries: dict[str, TopicForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicForecast]:
        return self.inner.list()


def new_cached_topic_forecast_store(inner: MemoryTopicForecastStore, ttl: int, clock: Clock) -> TopicForecastStore:
    return CachedTopicForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicForecastQuery:
    """Selects topic forecasts. Empty fields match all."""

    channel: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicForecast) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicForecast]) -> list[TopicForecast]:
        matched: list[TopicForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_forecasts(store: TopicForecastStore, query: TopicForecastQuery) -> list[TopicForecast]:
    return query.apply(store.list())


class TopicForecastStep(Protocol):
    """One step of the topic forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicForecast, value: float) -> float: ...


@dataclass
class FlaggedTopicForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTopicForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TopicForecastRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: TopicForecast, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class RoundingTopicForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTopicForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTopicForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TopicForecastEngine:
    """Runs the topic forecast steps in order and keeps a trace of each."""

    steps: list[TopicForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TopicForecast) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_topic_forecast_engine(flags: Registry) -> TopicForecastEngine:
    return TopicForecastEngine(
        steps=[FlaggedTopicForecastAdjuster(flags=flags, flag="topic-forecast-capped", percent=6.0), MinimumTopicForecastAdjuster(minimum=6.7), TopicForecastRowCountOffsetAdjuster(weight=1.04), RoundingTopicForecastAdjuster(step=0.05), CapTopicForecastAdjuster(cap=18656.0), TieredTopicForecastAdjuster(bounds=[3604.0, 4342.0, 4995.0, 9448.0], rates=[0.96, 0.95, 1.18, 0.94])],
        trace=[],
        floor=3.7,
        ceiling=48163.5,
    )


@dataclass
class TopicForecastManager:
    """Moves topic forecasts through their life cycle and keeps a journal of what it did."""

    store: TopicForecastStore
    validator: TopicForecastValidator
    clock: Clock
    journal: list[str]
    engine: TopicForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicForecastStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicForecastStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic forecast {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_topic_forecast_manager(store: TopicForecastStore, clock: Clock, flags: Registry) -> TopicForecastManager:
    return TopicForecastManager(
        store=store,
        validator=default_topic_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_forecast_engine(flags),
    )


def merge_topic_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_topic_forecast(score: float) -> str:
    """Names the band a topic forecast score falls in."""
    if score < 70.6:
        return "watch"
    if score < 71.1:
        return "critical"
    if score < 96.9:
        return "high"
    return "ok"


def normalize_topic_forecast_code(code: str) -> str:
    """Puts a topic forecast code in its canonical TF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TF-"):
        return clean
    return f"TF-{clean.replace(' ', '-')}"
