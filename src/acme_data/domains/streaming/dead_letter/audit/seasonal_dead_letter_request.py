"""Seasonal dead letter requests: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalDeadLetterRequestStatus(StrEnum):
    """Where a seasonal dead letter request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalDeadLetterRequest:
    """One seasonal dead letter request, with what the planners need to act on it."""

    code: str
    name: str
    retries: int
    discount: float
    weight: float
    status: SeasonalDeadLetterRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDeadLetterRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDeadLetterRequestStatus) -> bool:
        match self.status:
            case SeasonalDeadLetterRequestStatus.PLANNED:
                match next_:
                    case SeasonalDeadLetterRequestStatus.COMPLETED:
                        return True
                return False
            case SeasonalDeadLetterRequestStatus.SCHEDULED:
                return next_ == SeasonalDeadLetterRequestStatus.COMPLETED or next_ == SeasonalDeadLetterRequestStatus.CANCELLED
            case SeasonalDeadLetterRequestStatus.IN_PROGRESS:
                match next_:
                    case SeasonalDeadLetterRequestStatus.CANCELLED:
                        return True
                return False
            case SeasonalDeadLetterRequestStatus.COMPLETED:
                match next_:
                    case SeasonalDeadLetterRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalDeadLetterRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal dead letter request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_exposure(self) -> float:
        return round(float(self.retries) - self.weight, 2)

    def copy(self) -> SeasonalDeadLetterRequest:
        return SeasonalDeadLetterRequest(
            code=self.code,
            name=self.name,
            retries=self.retries,
            discount=self.discount,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_dead_letter_request(code: str, name: str) -> SeasonalDeadLetterRequest:
    """Starts a seasonal dead letter request in status planned."""
    return SeasonalDeadLetterRequest(
        code=code,
        name=name,
        retries=0,
        discount=0.0,
        weight=0.0,
        status=SeasonalDeadLetterRequestStatus.PLANNED,
    )


class SeasonalDeadLetterRequestRule(Protocol):
    """A rule a seasonal dead letter request must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDeadLetterRequest) -> list[str]: ...


@dataclass
class SeasonalDeadLetterRequestNameLengthRule:
    max_length: int

    def check(self, item: SeasonalDeadLetterRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDeadLetterRequestRequiredCodeRule:
    message: str

    def check(self, item: SeasonalDeadLetterRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDeadLetterRequestCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalDeadLetterRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDeadLetterRequestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalDeadLetterRequest) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDeadLetterRequestWeightRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalDeadLetterRequest) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalDeadLetterRequestValidator:
    """Runs every rule of a seasonal dead letter request."""

    rules: list[SeasonalDeadLetterRequestRule]

    def validate(self, item: SeasonalDeadLetterRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalDeadLetterRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDeadLetterRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_dead_letter_request_validator() -> SeasonalDeadLetterRequestValidator:
    return SeasonalDeadLetterRequestValidator(
        rules=[SeasonalDeadLetterRequestNameLengthRule(max_length=32), SeasonalDeadLetterRequestRequiredCodeRule(message="seasonal dead letter request needs this field"), SeasonalDeadLetterRequestCodeLengthRule(max_length=80), SeasonalDeadLetterRequestDiscountRangeRule(min=0.2, max=3817.6), SeasonalDeadLetterRequestWeightRangeRule(min=8.4, max=2247.2)],
    )


class SeasonalDeadLetterRequestStore(Protocol):
    """Keeps seasonal dead letter requests by code."""

    def find(self, code: str) -> SeasonalDeadLetterRequest | None: ...

    def save(self, item: SeasonalDeadLetterRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDeadLetterRequest]: ...


@dataclass
class MemorySeasonalDeadLetterRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDeadLetterRequest]
    order: list[str]

    def find(self, code: str) -> SeasonalDeadLetterRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDeadLetterRequest) -> None:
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

    def list(self) -> list[SeasonalDeadLetterRequest]:
        out: list[SeasonalDeadLetterRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_dead_letter_request_store() -> SeasonalDeadLetterRequestStore:
    return MemorySeasonalDeadLetterRequestStore(items={}, order=[])


@dataclass
class CachedSeasonalDeadLetterRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDeadLetterRequestStore
    entries: dict[str, SeasonalDeadLetterRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDeadLetterRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDeadLetterRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDeadLetterRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDeadLetterRequest]:
        return self.inner.list()


def new_cached_seasonal_dead_letter_request_store(
    inner: MemorySeasonalDeadLetterRequestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDeadLetterRequestStore:
    return CachedSeasonalDeadLetterRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDeadLetterRequestQuery:
    """Selects seasonal dead letter requests. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDeadLetterRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDeadLetterRequest]) -> list[SeasonalDeadLetterRequest]:
        matched: list[SeasonalDeadLetterRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_dead_letter_requests(
    store: SeasonalDeadLetterRequestStore,
    query: SeasonalDeadLetterRequestQuery,
) -> list[SeasonalDeadLetterRequest]:
    return query.apply(store.list())


class SeasonalDeadLetterRequestFactor(Protocol):
    """One step of the seasonal dead letter request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDeadLetterRequest, value: float) -> float: ...


@dataclass
class NameSeasonalDeadLetterRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalDeadLetterRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSeasonalDeadLetterRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalDeadLetterRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSeasonalDeadLetterRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalDeadLetterRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalDeadLetterRequestEngine:
    """Runs the seasonal dead letter request steps in order and keeps a trace of each."""

    steps: list[SeasonalDeadLetterRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalDeadLetterRequest) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalDeadLetterRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_dead_letter_request_engine() -> SeasonalDeadLetterRequestEngine:
    return SeasonalDeadLetterRequestEngine(
        steps=[NameSeasonalDeadLetterRequestAdjuster(factors={"south": 0.94}), TieredSeasonalDeadLetterRequestAdjuster(bounds=[4059.0, 5052.0, 7394.0], rates=[0.86, 1.11, 1.12]), CapSeasonalDeadLetterRequestAdjuster(cap=39867.0)],
        trace=[],
        floor=1.7,
        ceiling=92932.2,
    )


@dataclass
class SeasonalDeadLetterRequestView:
    """How screens and exports show a seasonal dead letter request."""

    code_text: str
    name_text: str
    retries: str
    discount: str
    weight: str
    status_label: str


def to_seasonal_dead_letter_request_view(item: SeasonalDeadLetterRequest) -> SeasonalDeadLetterRequestView:
    return SeasonalDeadLetterRequestView(
        code_text=item.code,
        name_text=truncate(item.name, 64),
        retries=str(item.retries),
        discount=format(item.discount, ".2f"),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_dead_letter_request_views(
    items: list[SeasonalDeadLetterRequest],
) -> list[SeasonalDeadLetterRequestView]:
    views: list[SeasonalDeadLetterRequestView] = []
    for item in items:
        views.append(to_seasonal_dead_letter_request_view(item))
    return views


def sum_seasonal_dead_letter_request_view(view: SeasonalDeadLetterRequestView) -> float:
    parsed_retries = int(view.retries)
    parsed_discount = float(view.discount)
    parsed_weight = float(view.weight)
    return float(parsed_retries) + parsed_discount + parsed_weight


def seasonal_dead_letter_request_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_seasonal_dead_letter_request(score: float) -> str:
    """Names the band a seasonal dead letter request score falls in."""
    if score < 10.6:
        return "watch"
    if score < 99.7:
        return "medium"
    return "low"


def probe_seasonal_dead_letter_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-dead-letter-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
