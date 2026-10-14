"""Weighted throttle requests: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedThrottleRequestStatus(StrEnum):
    """Where a weighted throttle request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedThrottleRequest:
    """One weighted throttle request, with what the planners need to act on it."""

    code: str
    title: str
    row_count: int
    sample_rate: float
    source: str
    amount: float
    threshold: float
    feature_name: str
    margin: float
    summary: str
    locale: str
    status: WeightedThrottleRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedThrottleRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedThrottleRequestStatus) -> bool:
        match self.status:
            case WeightedThrottleRequestStatus.OPEN:
                match next_:
                    case WeightedThrottleRequestStatus.IN_REVIEW | WeightedThrottleRequestStatus.REOPENED:
                        return True
                return False
            case WeightedThrottleRequestStatus.IN_REVIEW:
                match next_:
                    case WeightedThrottleRequestStatus.RESOLVED:
                        return True
                return False
            case WeightedThrottleRequestStatus.RESOLVED:
                return next_ == WeightedThrottleRequestStatus.REOPENED or next_ == WeightedThrottleRequestStatus.ARCHIVED
            case WeightedThrottleRequestStatus.REOPENED:
                match next_:
                    case WeightedThrottleRequestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedThrottleRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted throttle request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(self.margin * float(self.row_count), 2)

    def copy(self) -> WeightedThrottleRequest:
        return WeightedThrottleRequest(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            sample_rate=self.sample_rate,
            source=self.source,
            amount=self.amount,
            threshold=self.threshold,
            feature_name=self.feature_name,
            margin=self.margin,
            summary=self.summary,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_throttle_request(code: str, title: str) -> WeightedThrottleRequest:
    """Starts a weighted throttle request in status open."""
    return WeightedThrottleRequest(
        code=code,
        title=title,
        row_count=0,
        sample_rate=0.0,
        source="",
        amount=0.0,
        threshold=0.0,
        feature_name="",
        margin=0.0,
        summary="",
        locale="",
        status=WeightedThrottleRequestStatus.OPEN,
    )


class WeightedThrottleRequestRule(Protocol):
    """A rule a weighted throttle request must pass. Check returns its problems, or none."""

    def check(self, item: WeightedThrottleRequest) -> list[str]: ...


@dataclass
class WeightedThrottleRequestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: WeightedThrottleRequest) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedThrottleRequestCodePrefixRule:
    prefix: str

    def check(self, item: WeightedThrottleRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedThrottleRequestRowCountRangeRule:
    min: int
    max: int

    def check(self, item: WeightedThrottleRequest) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class WeightedThrottleRequestRequiredCodeRule:
    message: str

    def check(self, item: WeightedThrottleRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedThrottleRequestFeatureNameLengthRule:
    max_length: int

    def check(self, item: WeightedThrottleRequest) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedThrottleRequestTitleLengthRule:
    max_length: int

    def check(self, item: WeightedThrottleRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedThrottleRequestValidator:
    """Runs every rule of a weighted throttle request."""

    rules: list[WeightedThrottleRequestRule]

    def validate(self, item: WeightedThrottleRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedThrottleRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedThrottleRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_throttle_request_validator() -> WeightedThrottleRequestValidator:
    return WeightedThrottleRequestValidator(
        rules=[WeightedThrottleRequestSampleRateRangeRule(min=6.4, max=3701.5), WeightedThrottleRequestCodePrefixRule(prefix="ACM"), WeightedThrottleRequestRowCountRangeRule(min=80, max=86400), WeightedThrottleRequestRequiredCodeRule(message="weighted throttle request needs an entry"), WeightedThrottleRequestFeatureNameLengthRule(max_length=255), WeightedThrottleRequestTitleLengthRule(max_length=86400)],
    )


class WeightedThrottleRequestStore(Protocol):
    """Keeps weighted throttle requests by code."""

    def find(self, code: str) -> WeightedThrottleRequest | None: ...

    def save(self, item: WeightedThrottleRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedThrottleRequest]: ...


@dataclass
class MemoryWeightedThrottleRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedThrottleRequest]
    order: list[str]

    def find(self, code: str) -> WeightedThrottleRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedThrottleRequest) -> None:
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

    def list(self) -> list[WeightedThrottleRequest]:
        out: list[WeightedThrottleRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_throttle_request_store() -> WeightedThrottleRequestStore:
    return MemoryWeightedThrottleRequestStore(items={}, order=[])


@dataclass
class CachedWeightedThrottleRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedThrottleRequestStore
    entries: dict[str, WeightedThrottleRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedThrottleRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedThrottleRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedThrottleRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedThrottleRequest]:
        return self.inner.list()


def new_cached_weighted_throttle_request_store(
    inner: MemoryWeightedThrottleRequestStore,
    ttl: int,
    clock: Clock,
) -> WeightedThrottleRequestStore:
    return CachedWeightedThrottleRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedThrottleRequestQuery:
    """Selects weighted throttle requests. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedThrottleRequest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedThrottleRequest]) -> list[WeightedThrottleRequest]:
        matched: list[WeightedThrottleRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_throttle_requests(
    store: WeightedThrottleRequestStore,
    query: WeightedThrottleRequestQuery,
) -> list[WeightedThrottleRequest]:
    return query.apply(store.list())


class WeightedThrottleRequestFactor(Protocol):
    """One step of the weighted throttle request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedThrottleRequest, value: float) -> float: ...


@dataclass
class WeightedThrottleRequestSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: WeightedThrottleRequest, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class MinimumWeightedThrottleRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedThrottleRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapWeightedThrottleRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedThrottleRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedThrottleRequestEngine:
    """Runs the weighted throttle request steps in order and keeps a trace of each."""

    steps: list[WeightedThrottleRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedThrottleRequest) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[WeightedThrottleRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_throttle_request_engine() -> WeightedThrottleRequestEngine:
    return WeightedThrottleRequestEngine(
        steps=[WeightedThrottleRequestSampleRateOffsetAdjuster(weight=0.57), MinimumWeightedThrottleRequestAdjuster(minimum=47.1), CapWeightedThrottleRequestAdjuster(cap=31535.0)],
        trace=[],
        floor=2.0,
        ceiling=46120.0,
    )


def weighted_throttle_request_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def weighted_throttle_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_weighted_throttle_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
