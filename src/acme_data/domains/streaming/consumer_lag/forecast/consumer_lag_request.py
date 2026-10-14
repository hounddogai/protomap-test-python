"""Consumer lag requests: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class ConsumerLagRequestStatus(StrEnum):
    """Where a consumer lag request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsumerLagRequest:
    """A consumer lag request as the consumer lag team keeps it."""

    code: str
    title: str
    watermark: int
    accuracy: float
    version: int
    status: ConsumerLagRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagRequestStatus) -> bool:
        match self.status:
            case ConsumerLagRequestStatus.PLANNED:
                match next_:
                    case ConsumerLagRequestStatus.COMPLETED:
                        return True
                return False
            case ConsumerLagRequestStatus.SCHEDULED:
                match next_:
                    case ConsumerLagRequestStatus.IN_PROGRESS | ConsumerLagRequestStatus.CANCELLED:
                        return True
                return False
            case ConsumerLagRequestStatus.IN_PROGRESS:
                match next_:
                    case ConsumerLagRequestStatus.COMPLETED | ConsumerLagRequestStatus.CANCELLED:
                        return True
                return False
            case ConsumerLagRequestStatus.COMPLETED:
                return next_ == ConsumerLagRequestStatus.CANCELLED
        return False

    def move_to(self, next_: ConsumerLagRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(float(self.watermark) * float(self.version), 2)

    def copy(self) -> ConsumerLagRequest:
        return ConsumerLagRequest(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            accuracy=self.accuracy,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consumer_lag_request(code: str, title: str) -> ConsumerLagRequest:
    """Starts a consumer lag request in status planned."""
    return ConsumerLagRequest(
        code=code,
        title=title,
        watermark=0,
        accuracy=0.0,
        version=0,
        status=ConsumerLagRequestStatus.PLANNED,
    )


class ConsumerLagRequestRule(Protocol):
    """A rule a consumer lag request must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagRequest) -> list[str]: ...


@dataclass
class ConsumerLagRequestAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ConsumerLagRequest) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagRequestRequiredTitleRule:
    message: str

    def check(self, item: ConsumerLagRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagRequestWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagRequest) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsumerLagRequestRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagRequestCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagRequestValidator:
    """Runs every rule of a consumer lag request."""

    rules: list[ConsumerLagRequestRule]

    def validate(self, item: ConsumerLagRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_request_validator() -> ConsumerLagRequestValidator:
    return ConsumerLagRequestValidator(
        rules=[ConsumerLagRequestAccuracyRangeRule(min=8.2, max=1706.7), ConsumerLagRequestRequiredTitleRule(message="consumer lag request needs this field"), ConsumerLagRequestWatermarkRangeRule(min=1000, max=86400), ConsumerLagRequestRequiredCodeRule(message="consumer lag request needs an entry"), ConsumerLagRequestCodeLengthRule(max_length=16)],
    )


class ConsumerLagRequestStore(Protocol):
    """Keeps consumer lag requests by code."""

    def find(self, code: str) -> ConsumerLagRequest | None: ...

    def save(self, item: ConsumerLagRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagRequest]: ...


@dataclass
class MemoryConsumerLagRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagRequest]
    order: list[str]

    def find(self, code: str) -> ConsumerLagRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagRequest) -> None:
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

    def list(self) -> list[ConsumerLagRequest]:
        out: list[ConsumerLagRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_request_store() -> ConsumerLagRequestStore:
    return MemoryConsumerLagRequestStore(items={}, order=[])


@dataclass
class CachedConsumerLagRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagRequestStore
    entries: dict[str, ConsumerLagRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagRequest]:
        return self.inner.list()


def new_cached_consumer_lag_request_store(
    inner: MemoryConsumerLagRequestStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagRequestStore:
    return CachedConsumerLagRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagRequestQuery:
    """Selects consumer lag requests. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagRequest]) -> list[ConsumerLagRequest]:
        matched: list[ConsumerLagRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_requests(
    store: ConsumerLagRequestStore,
    query: ConsumerLagRequestQuery,
) -> list[ConsumerLagRequest]:
    return query.apply(store.list())


class ConsumerLagRequestStep(Protocol):
    """One step of the consumer lag request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagRequest, value: float) -> float: ...


@dataclass
class ConsumerLagRequestWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: ConsumerLagRequest, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class CapConsumerLagRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedConsumerLagRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConsumerLagRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentConsumerLagRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConsumerLagRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsumerLagRequestEngine:
    """Runs the consumer lag request steps in order and keeps a trace of each."""

    steps: list[ConsumerLagRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConsumerLagRequest) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[ConsumerLagRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_consumer_lag_request_engine(flags: Registry) -> ConsumerLagRequestEngine:
    return ConsumerLagRequestEngine(
        steps=[ConsumerLagRequestWatermarkOffsetAdjuster(weight=1.2), CapConsumerLagRequestAdjuster(cap=17946.0), FlaggedConsumerLagRequestAdjuster(flags=flags, flag="consumer-lag-request-fallback", percent=5.3), MinimumConsumerLagRequestAdjuster(minimum=22.8), PercentConsumerLagRequestAdjuster(percent=-13.1), TieredConsumerLagRequestAdjuster(bounds=[6661.0, 7641.0], rates=[1.2, 1.04])],
        trace=[],
        floor=2.7,
        ceiling=12305.1,
    )


@dataclass
class ConsumerLagRequestView:
    """How screens and exports show a consumer lag request."""

    code_text: str
    title: str
    watermark: str
    accuracy: str
    version_text: str
    status_label: str


def to_consumer_lag_request_view(item: ConsumerLagRequest) -> ConsumerLagRequestView:
    return ConsumerLagRequestView(
        code_text=item.code,
        title=truncate(item.title, 120),
        watermark=str(item.watermark),
        accuracy=format(item.accuracy, ".2f"),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_request_views(items: list[ConsumerLagRequest]) -> list[ConsumerLagRequestView]:
    views: list[ConsumerLagRequestView] = []
    for item in items:
        views.append(to_consumer_lag_request_view(item))
    return views


def sum_consumer_lag_request_view(view: ConsumerLagRequestView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_accuracy = float(view.accuracy)
    parsed_version = int(view.version_text)
    return float(parsed_watermark) + parsed_accuracy + float(parsed_version)


@dataclass
class ConsumerLagRequestService:
    """Moves consumer lag requests through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagRequestStore
    validator: ConsumerLagRequestValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagRequestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagRequestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag request {code} not found")
        result = self.engine.compute(item)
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


def new_consumer_lag_request_service(
    store: ConsumerLagRequestStore,
    clock: Clock,
    flags: Registry,
) -> ConsumerLagRequestService:
    return ConsumerLagRequestService(
        store=store,
        validator=default_consumer_lag_request_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_request_engine(flags),
    )


def consumer_lag_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19996.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19996.0:
            break
        spent += amount
        accepted += 1
    return accepted


def consumer_lag_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_consumer_lag_request(score: float) -> str:
    """Names the band a consumer lag request score falls in."""
    if score < 7.4:
        return "watch"
    if score < 14.2:
        return "medium"
    if score < 20.0:
        return "elevated"
    if score < 24.5:
        return "minimal"
    return "ok"
