"""Regional check run requests: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class RegionalCheckRunRequestStatus(StrEnum):
    """Where a regional check run request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalCheckRunRequest:
    """A regional check run request. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    channel: str
    updated_at: int
    model_id: str
    null_ratio: float
    version: int
    column: str
    status: RegionalCheckRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCheckRunRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalCheckRunRequestStatus) -> bool:
        match self.status:
            case RegionalCheckRunRequestStatus.PLANNED:
                match next_:
                    case RegionalCheckRunRequestStatus.IN_PROGRESS:
                        return True
                return False
            case RegionalCheckRunRequestStatus.SCHEDULED:
                match next_:
                    case RegionalCheckRunRequestStatus.IN_PROGRESS | RegionalCheckRunRequestStatus.CANCELLED:
                        return True
                return False
            case RegionalCheckRunRequestStatus.IN_PROGRESS:
                return next_ == RegionalCheckRunRequestStatus.CANCELLED
            case RegionalCheckRunRequestStatus.COMPLETED:
                return next_ == RegionalCheckRunRequestStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalCheckRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional check run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_load(self) -> float:
        return round(self.null_ratio * self.score, 2)

    def copy(self) -> RegionalCheckRunRequest:
        return RegionalCheckRunRequest(
            code=self.code,
            label=self.label,
            score=self.score,
            channel=self.channel,
            updated_at=self.updated_at,
            model_id=self.model_id,
            null_ratio=self.null_ratio,
            version=self.version,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_check_run_request(code: str, label: str) -> RegionalCheckRunRequest:
    """Starts a regional check run request in status planned."""
    return RegionalCheckRunRequest(
        code=code,
        label=label,
        score=0.0,
        channel="",
        updated_at=0,
        model_id="",
        null_ratio=0.0,
        version=0,
        column="",
        status=RegionalCheckRunRequestStatus.PLANNED,
    )


class RegionalCheckRunRequestRule(Protocol):
    """A rule a regional check run request must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCheckRunRequest) -> list[str]: ...


@dataclass
class RegionalCheckRunRequestModelIdLengthRule:
    max_length: int

    def check(self, item: RegionalCheckRunRequest) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCheckRunRequestRequiredCodeRule:
    message: str

    def check(self, item: RegionalCheckRunRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCheckRunRequestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RegionalCheckRunRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class RegionalCheckRunRequestCodePrefixRule:
    prefix: str

    def check(self, item: RegionalCheckRunRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalCheckRunRequestRequiredModelIdRule:
    message: str

    def check(self, item: RegionalCheckRunRequest) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCheckRunRequestNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalCheckRunRequest) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalCheckRunRequestValidator:
    """Runs every rule of a regional check run request."""

    rules: list[RegionalCheckRunRequestRule]

    def validate(self, item: RegionalCheckRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalCheckRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCheckRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_check_run_request_validator() -> RegionalCheckRunRequestValidator:
    return RegionalCheckRunRequestValidator(
        rules=[RegionalCheckRunRequestModelIdLengthRule(max_length=1000), RegionalCheckRunRequestRequiredCodeRule(message="regional check run request needs a value"), RegionalCheckRunRequestAllowedLabelRule(allowed=["global", "scheduled", "lenient"]), RegionalCheckRunRequestCodePrefixRule(prefix="Q"), RegionalCheckRunRequestRequiredModelIdRule(message="regional check run request needs an entry"), RegionalCheckRunRequestNullRatioRangeRule(min=7.1, max=573.2)],
    )


class RegionalCheckRunRequestStore(Protocol):
    """Keeps regional check run requests by code."""

    def find(self, code: str) -> RegionalCheckRunRequest | None: ...

    def save(self, item: RegionalCheckRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCheckRunRequest]: ...


@dataclass
class MemoryRegionalCheckRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCheckRunRequest]
    order: list[str]

    def find(self, code: str) -> RegionalCheckRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCheckRunRequest) -> None:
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

    def list(self) -> list[RegionalCheckRunRequest]:
        out: list[RegionalCheckRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_check_run_request_store() -> RegionalCheckRunRequestStore:
    return MemoryRegionalCheckRunRequestStore(items={}, order=[])


@dataclass
class CachedRegionalCheckRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCheckRunRequestStore
    entries: dict[str, RegionalCheckRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCheckRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCheckRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCheckRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCheckRunRequest]:
        return self.inner.list()


def new_cached_regional_check_run_request_store(
    inner: MemoryRegionalCheckRunRequestStore,
    ttl: int,
    clock: Clock,
) -> RegionalCheckRunRequestStore:
    return CachedRegionalCheckRunRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCheckRunRequestQuery:
    """Selects regional check run requests. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCheckRunRequest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCheckRunRequest]) -> list[RegionalCheckRunRequest]:
        matched: list[RegionalCheckRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_check_run_requests(
    store: RegionalCheckRunRequestStore,
    query: RegionalCheckRunRequestQuery,
) -> list[RegionalCheckRunRequest]:
    return query.apply(store.list())


class RegionalCheckRunRequestAdjuster(Protocol):
    """One step of the regional check run request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCheckRunRequest, value: float) -> float: ...


@dataclass
class MinimumRegionalCheckRunRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCheckRunRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRegionalCheckRunRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCheckRunRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRegionalCheckRunRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalCheckRunRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelRegionalCheckRunRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RegionalCheckRunRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalCheckRunRequestNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: RegionalCheckRunRequest, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class CapRegionalCheckRunRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalCheckRunRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalCheckRunRequestEngine:
    """Runs the regional check run request steps in order and keeps a trace of each."""

    steps: list[RegionalCheckRunRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalCheckRunRequest) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalCheckRunRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_check_run_request_engine(flags: Registry) -> RegionalCheckRunRequestEngine:
    return RegionalCheckRunRequestEngine(
        steps=[MinimumRegionalCheckRunRequestAdjuster(minimum=5.6), FlaggedRegionalCheckRunRequestAdjuster(flags=flags, flag="regional-check-run-request-seasonal", percent=3.9), PercentRegionalCheckRunRequestAdjuster(percent=-20.6), ChannelRegionalCheckRunRequestAdjuster(factors={"south": 1.29, "north": 0.85, "west": 0.76}), RegionalCheckRunRequestNullRatioOffsetAdjuster(weight=1.98), CapRegionalCheckRunRequestAdjuster(cap=39657.0)],
        trace=[],
        floor=4.2,
        ceiling=3806.1,
    )


def regional_check_run_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_regional_check_run_request_code(code: str) -> str:
    """Puts a regional check run request code in its canonical RCRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCRR-"):
        return clean
    return f"RCRR-{clean.replace(' ', '-')}"


def regional_check_run_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_regional_check_run_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
