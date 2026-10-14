"""Batched dimension requests: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.schedule.dimension_override import dimension_override_weight
from acme_data.domains.semantic.dimension.schedule.rolling_dimension_schedule import RollingDimensionSchedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedDimensionRequestStatus(StrEnum):
    """Where a batched dimension request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedDimensionRequest:
    """The record of a batched dimension request and its current status."""

    code: str
    name: str
    job_id: str
    channel: str
    sequence: int
    timezone: str
    bytes_scanned: int
    status: BatchedDimensionRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDimensionRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedDimensionRequestStatus) -> bool:
        match self.status:
            case BatchedDimensionRequestStatus.IDLE:
                return next_ == BatchedDimensionRequestStatus.WARMING
            case BatchedDimensionRequestStatus.WARMING:
                return next_ == BatchedDimensionRequestStatus.READY or next_ == BatchedDimensionRequestStatus.DRAINING
            case BatchedDimensionRequestStatus.READY:
                return next_ == BatchedDimensionRequestStatus.STOPPED
            case BatchedDimensionRequestStatus.DRAINING:
                match next_:
                    case BatchedDimensionRequestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedDimensionRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched dimension request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.bytes_scanned) + float(self.sequence), 2)

    def copy(self) -> BatchedDimensionRequest:
        return BatchedDimensionRequest(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            channel=self.channel,
            sequence=self.sequence,
            timezone=self.timezone,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_dimension_request(code: str, name: str) -> BatchedDimensionRequest:
    """Starts a batched dimension request in status idle."""
    return BatchedDimensionRequest(
        code=code,
        name=name,
        job_id="",
        channel="",
        sequence=0,
        timezone="",
        bytes_scanned=0,
        status=BatchedDimensionRequestStatus.IDLE,
    )


class BatchedDimensionRequestRule(Protocol):
    """A rule a batched dimension request must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDimensionRequest) -> list[str]: ...


@dataclass
class BatchedDimensionRequestRequiredNameRule:
    message: str

    def check(self, item: BatchedDimensionRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDimensionRequestCodeLengthRule:
    max_length: int

    def check(self, item: BatchedDimensionRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDimensionRequestRequiredCodeRule:
    message: str

    def check(self, item: BatchedDimensionRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDimensionRequestRequiredJobIdRule:
    message: str

    def check(self, item: BatchedDimensionRequest) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDimensionRequestCodePrefixRule:
    prefix: str

    def check(self, item: BatchedDimensionRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedDimensionRequestBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: BatchedDimensionRequest) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class BatchedDimensionRequestValidator:
    """Runs every rule of a batched dimension request."""

    rules: list[BatchedDimensionRequestRule]

    def validate(self, item: BatchedDimensionRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedDimensionRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDimensionRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_dimension_request_validator() -> BatchedDimensionRequestValidator:
    return BatchedDimensionRequestValidator(
        rules=[BatchedDimensionRequestRequiredNameRule(message="batched dimension request needs this field"), BatchedDimensionRequestCodeLengthRule(max_length=3600), BatchedDimensionRequestRequiredCodeRule(message="batched dimension request needs this field"), BatchedDimensionRequestRequiredJobIdRule(message="batched dimension request needs an entry"), BatchedDimensionRequestCodePrefixRule(prefix="Q"), BatchedDimensionRequestBytesScannedRangeRule(min=3600, max=86400)],
    )


class BatchedDimensionRequestStore(Protocol):
    """Keeps batched dimension requests by code."""

    def find(self, code: str) -> BatchedDimensionRequest | None: ...

    def save(self, item: BatchedDimensionRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDimensionRequest]: ...


@dataclass
class MemoryBatchedDimensionRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDimensionRequest]
    order: list[str]

    def find(self, code: str) -> BatchedDimensionRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDimensionRequest) -> None:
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

    def list(self) -> list[BatchedDimensionRequest]:
        out: list[BatchedDimensionRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_dimension_request_store() -> BatchedDimensionRequestStore:
    return MemoryBatchedDimensionRequestStore(items={}, order=[])


@dataclass
class CachedBatchedDimensionRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDimensionRequestStore
    entries: dict[str, BatchedDimensionRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDimensionRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDimensionRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDimensionRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDimensionRequest]:
        return self.inner.list()


def new_cached_batched_dimension_request_store(
    inner: MemoryBatchedDimensionRequestStore,
    ttl: int,
    clock: Clock,
) -> BatchedDimensionRequestStore:
    return CachedBatchedDimensionRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDimensionRequestQuery:
    """Selects batched dimension requests. Empty fields match all."""

    channel: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDimensionRequest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDimensionRequest]) -> list[BatchedDimensionRequest]:
        matched: list[BatchedDimensionRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_dimension_requests(
    store: BatchedDimensionRequestStore,
    query: BatchedDimensionRequestQuery,
) -> list[BatchedDimensionRequest]:
    return query.apply(store.list())


class BatchedDimensionRequestStep(Protocol):
    """One step of the batched dimension request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDimensionRequest, value: float) -> float: ...


@dataclass
class CapBatchedDimensionRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedDimensionRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedDimensionRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedDimensionRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedDimensionRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedDimensionRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelBatchedDimensionRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: BatchedDimensionRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBatchedDimensionRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedDimensionRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedDimensionRequestEngine:
    """Runs the batched dimension request steps in order and keeps a trace of each."""

    steps: list[BatchedDimensionRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedDimensionRequest) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[BatchedDimensionRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_dimension_request_engine(flags: Registry) -> BatchedDimensionRequestEngine:
    return BatchedDimensionRequestEngine(
        steps=[CapBatchedDimensionRequestAdjuster(cap=3516.0), TieredBatchedDimensionRequestAdjuster(bounds=[582.0, 6460.0], rates=[1.15, 0.88]), MinimumBatchedDimensionRequestAdjuster(minimum=25.4), ChannelBatchedDimensionRequestAdjuster(factors={"north": 1.05}), FlaggedBatchedDimensionRequestAdjuster(flags=flags, flag="batched-dimension-request-scheduled", percent=-9.7)],
        trace=[],
        floor=2.2,
        ceiling=42124.6,
    )


@dataclass
class BatchedDimensionRequestView:
    """How screens and exports show a batched dimension request."""

    code: str
    name: str
    job_id_text: str
    channel: str
    sequence_text: str
    timezone: str
    bytes_scanned_text: str
    status_label: str


def to_batched_dimension_request_view(item: BatchedDimensionRequest) -> BatchedDimensionRequestView:
    return BatchedDimensionRequestView(
        code=truncate(item.code, 120),
        name=item.name,
        job_id_text=item.job_id,
        channel=item.channel,
        sequence_text=str(item.sequence),
        timezone=truncate(item.timezone, 120),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_batched_dimension_request_views(items: list[BatchedDimensionRequest]) -> list[BatchedDimensionRequestView]:
    views: list[BatchedDimensionRequestView] = []
    for item in items:
        views.append(to_batched_dimension_request_view(item))
    return views


def sum_batched_dimension_request_view(view: BatchedDimensionRequestView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_sequence) + float(parsed_bytes_scanned)


def merge_batched_dimension_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_batched_dimension_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-dimension-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_dimension_request(score: float) -> str:
    """Names the band a batched dimension request score falls in."""
    if score < 59.3:
        return "low"
    if score < 98.6:
        return "critical"
    return "medium"


def summarize_rolling_dimension_schedules_for_request(items: list[RollingDimensionSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_batched_dimension_requests_from_schedule(
    items: list[RollingDimensionSchedule],
) -> list[BatchedDimensionRequest]:
    out: list[BatchedDimensionRequest] = []
    for item in items:
        derived = new_batched_dimension_request(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_batched_dimension_request(item: BatchedDimensionRequest) -> float:
    return dimension_override_weight(5, True)
