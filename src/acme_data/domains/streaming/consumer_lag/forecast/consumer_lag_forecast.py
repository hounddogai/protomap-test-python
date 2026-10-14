"""Consumer lag forecasts: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ConsumerLagForecastStatus(StrEnum):
    """Where a consumer lag forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConsumerLagForecast:
    """A consumer lag forecast as the consumer lag team keeps it."""

    code: str
    name: str
    region: str
    maximum: float
    approved: bool
    visible: bool
    status: ConsumerLagForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagForecastStatus) -> bool:
        match self.status:
            case ConsumerLagForecastStatus.CREATED:
                match next_:
                    case ConsumerLagForecastStatus.VALIDATED | ConsumerLagForecastStatus.RETIRED:
                        return True
                return False
            case ConsumerLagForecastStatus.VALIDATED:
                return next_ == ConsumerLagForecastStatus.PUBLISHED
            case ConsumerLagForecastStatus.PUBLISHED:
                match next_:
                    case ConsumerLagForecastStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> ConsumerLagForecast:
        return ConsumerLagForecast(
            code=self.code,
            name=self.name,
            region=self.region,
            maximum=self.maximum,
            approved=self.approved,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_consumer_lag_forecast(code: str, name: str) -> ConsumerLagForecast:
    """Starts a consumer lag forecast in status created."""
    return ConsumerLagForecast(
        code=code,
        name=name,
        region="",
        maximum=0.0,
        approved=False,
        visible=False,
        status=ConsumerLagForecastStatus.CREATED,
    )


class ConsumerLagForecastRule(Protocol):
    """A rule a consumer lag forecast must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagForecast) -> list[str]: ...


@dataclass
class ConsumerLagForecastRequiredNameRule:
    message: str

    def check(self, item: ConsumerLagForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagForecastCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagForecastRequiredRegionRule:
    message: str

    def check(self, item: ConsumerLagForecast) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagForecastApprovedGuardRule:
    limit: float

    def check(self, item: ConsumerLagForecast) -> list[str]:
        if item.approved and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while approved"]
        return []


@dataclass
class ConsumerLagForecastValidator:
    """Runs every rule of a consumer lag forecast."""

    rules: list[ConsumerLagForecastRule]

    def validate(self, item: ConsumerLagForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_forecast_validator() -> ConsumerLagForecastValidator:
    return ConsumerLagForecastValidator(
        rules=[ConsumerLagForecastRequiredNameRule(message="consumer lag forecast needs an entry"), ConsumerLagForecastCodePrefixRule(prefix="REF"), ConsumerLagForecastRequiredRegionRule(message="consumer lag forecast needs a value"), ConsumerLagForecastApprovedGuardRule(limit=1.7)],
    )


class ConsumerLagForecastStore(Protocol):
    """Keeps consumer lag forecasts by code."""

    def find(self, code: str) -> ConsumerLagForecast | None: ...

    def save(self, item: ConsumerLagForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagForecast]: ...


@dataclass
class MemoryConsumerLagForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagForecast]
    order: list[str]

    def find(self, code: str) -> ConsumerLagForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagForecast) -> None:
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

    def list(self) -> list[ConsumerLagForecast]:
        out: list[ConsumerLagForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_forecast_store() -> ConsumerLagForecastStore:
    return MemoryConsumerLagForecastStore(items={}, order=[])


@dataclass
class CachedConsumerLagForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagForecastStore
    entries: dict[str, ConsumerLagForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagForecast]:
        return self.inner.list()


def new_cached_consumer_lag_forecast_store(
    inner: MemoryConsumerLagForecastStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagForecastStore:
    return CachedConsumerLagForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagForecastQuery:
    """Selects consumer lag forecasts. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagForecast) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagForecast]) -> list[ConsumerLagForecast]:
        matched: list[ConsumerLagForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_forecasts(
    store: ConsumerLagForecastStore,
    query: ConsumerLagForecastQuery,
) -> list[ConsumerLagForecast]:
    return query.apply(store.list())


@dataclass
class ConsumerLagForecastWorkflow:
    """Moves consumer lag forecasts through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagForecastStore
    validator: ConsumerLagForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagForecastStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagForecastStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_consumer_lag_forecast_workflow(
    store: ConsumerLagForecastStore,
    clock: Clock,
) -> ConsumerLagForecastWorkflow:
    return ConsumerLagForecastWorkflow(
        store=store,
        validator=default_consumer_lag_forecast_validator(),
        clock=clock,
        journal=[],
    )


def consumer_lag_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_consumer_lag_forecast(score: float) -> str:
    """Names the band a consumer lag forecast score falls in."""
    if score < 29.4:
        return "high"
    if score < 54.3:
        return "low"
    if score < 63.9:
        return "elevated"
    if score < 75.3:
        return "medium"
    return "minimal"


def consumer_lag_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def consumer_lag_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88211.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88211.0:
            break
        spent += amount
        accepted += 1
    return accepted
