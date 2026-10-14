"""Global schema requests: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.policy.consumer_lag_policy import (
    ConsumerLagPolicy,
    consumer_lag_policy_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalSchemaRequestStatus(StrEnum):
    """Where a global schema request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalSchemaRequest:
    """The record of a global schema request and its current status."""

    code: str
    title: str
    country: str
    updated_at: int
    job_id: str
    summary: str
    rate: float
    status: GlobalSchemaRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalSchemaRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalSchemaRequestStatus) -> bool:
        match self.status:
            case GlobalSchemaRequestStatus.REQUESTED:
                return next_ == GlobalSchemaRequestStatus.GRANTED or next_ == GlobalSchemaRequestStatus.REVOKED
            case GlobalSchemaRequestStatus.GRANTED:
                return next_ == GlobalSchemaRequestStatus.REVOKED or next_ == GlobalSchemaRequestStatus.EXPIRED
            case GlobalSchemaRequestStatus.REVOKED:
                return next_ == GlobalSchemaRequestStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalSchemaRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global schema request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_value(self) -> float:
        return round(float(self.updated_at) + self.rate, 2)

    def copy(self) -> GlobalSchemaRequest:
        return GlobalSchemaRequest(
            code=self.code,
            title=self.title,
            country=self.country,
            updated_at=self.updated_at,
            job_id=self.job_id,
            summary=self.summary,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_schema_request(code: str, title: str) -> GlobalSchemaRequest:
    """Starts a global schema request in status requested."""
    return GlobalSchemaRequest(
        code=code,
        title=title,
        country="",
        updated_at=0,
        job_id="",
        summary="",
        rate=0.0,
        status=GlobalSchemaRequestStatus.REQUESTED,
    )


class GlobalSchemaRequestRule(Protocol):
    """A rule a global schema request must pass. Check returns its problems, or none."""

    def check(self, item: GlobalSchemaRequest) -> list[str]: ...


@dataclass
class GlobalSchemaRequestCodePrefixRule:
    prefix: str

    def check(self, item: GlobalSchemaRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalSchemaRequestJobIdLengthRule:
    max_length: int

    def check(self, item: GlobalSchemaRequest) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalSchemaRequestRequiredJobIdRule:
    message: str

    def check(self, item: GlobalSchemaRequest) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalSchemaRequestRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalSchemaRequest) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class GlobalSchemaRequestTitleLengthRule:
    max_length: int

    def check(self, item: GlobalSchemaRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalSchemaRequestRequiredTitleRule:
    message: str

    def check(self, item: GlobalSchemaRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalSchemaRequestValidator:
    """Runs every rule of a global schema request."""

    rules: list[GlobalSchemaRequestRule]

    def validate(self, item: GlobalSchemaRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalSchemaRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalSchemaRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_schema_request_validator() -> GlobalSchemaRequestValidator:
    return GlobalSchemaRequestValidator(
        rules=[GlobalSchemaRequestCodePrefixRule(prefix="OPS"), GlobalSchemaRequestJobIdLengthRule(max_length=1000), GlobalSchemaRequestRequiredJobIdRule(message="global schema request needs a value"), GlobalSchemaRequestRateRangeRule(min=6.6, max=4984.7), GlobalSchemaRequestTitleLengthRule(max_length=32), GlobalSchemaRequestRequiredTitleRule(message="global schema request needs a value")],
    )


class GlobalSchemaRequestStore(Protocol):
    """Keeps global schema requests by code."""

    def find(self, code: str) -> GlobalSchemaRequest | None: ...

    def save(self, item: GlobalSchemaRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalSchemaRequest]: ...


@dataclass
class MemoryGlobalSchemaRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalSchemaRequest]
    order: list[str]

    def find(self, code: str) -> GlobalSchemaRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalSchemaRequest) -> None:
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

    def list(self) -> list[GlobalSchemaRequest]:
        out: list[GlobalSchemaRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_schema_request_store() -> GlobalSchemaRequestStore:
    return MemoryGlobalSchemaRequestStore(items={}, order=[])


@dataclass
class CachedGlobalSchemaRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalSchemaRequestStore
    entries: dict[str, GlobalSchemaRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalSchemaRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalSchemaRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalSchemaRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalSchemaRequest]:
        return self.inner.list()


def new_cached_global_schema_request_store(
    inner: MemoryGlobalSchemaRequestStore,
    ttl: int,
    clock: Clock,
) -> GlobalSchemaRequestStore:
    return CachedGlobalSchemaRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalSchemaRequestQuery:
    """Selects global schema requests. Empty fields match all."""

    country: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalSchemaRequest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalSchemaRequest]) -> list[GlobalSchemaRequest]:
        matched: list[GlobalSchemaRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_schema_requests(
    store: GlobalSchemaRequestStore,
    query: GlobalSchemaRequestQuery,
) -> list[GlobalSchemaRequest]:
    return query.apply(store.list())


class GlobalSchemaRequestFactor(Protocol):
    """One step of the global schema request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalSchemaRequest, value: float) -> float: ...


@dataclass
class CountryGlobalSchemaRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: GlobalSchemaRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlobalSchemaRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalSchemaRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalSchemaRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalSchemaRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalSchemaRequestEngine:
    """Runs the global schema request steps in order and keeps a trace of each."""

    steps: list[GlobalSchemaRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalSchemaRequest) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalSchemaRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_schema_request_engine(flags: Registry) -> GlobalSchemaRequestEngine:
    return GlobalSchemaRequestEngine(
        steps=[CountryGlobalSchemaRequestAdjuster(factors={"central": 1.36, "east": 0.73, "retail": 0.7}), FlaggedGlobalSchemaRequestAdjuster(flags=flags, flag="global-schema-request-lenient", percent=-0.0), TieredGlobalSchemaRequestAdjuster(bounds=[1162.0, 2563.0, 5610.0], rates=[0.89, 1.13, 0.96])],
        trace=[],
        floor=1.0,
        ceiling=31073.4,
    )


@dataclass
class GlobalSchemaRequestWorkflow:
    """Moves global schema requests through their life cycle and keeps a journal of what it did."""

    store: GlobalSchemaRequestStore
    validator: GlobalSchemaRequestValidator
    clock: Clock
    journal: list[str]
    engine: GlobalSchemaRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schema request {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalSchemaRequestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schema request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalSchemaRequestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schema request {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_schema_request_workflow(
    store: GlobalSchemaRequestStore,
    clock: Clock,
    flags: Registry,
) -> GlobalSchemaRequestWorkflow:
    return GlobalSchemaRequestWorkflow(
        store=store,
        validator=default_global_schema_request_validator(),
        clock=clock,
        journal=[],
        engine=default_global_schema_request_engine(flags),
    )


def global_schema_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_global_schema_request(score: float) -> str:
    """Names the band a global schema request score falls in."""
    if score < 56.0:
        return "critical"
    if score < 57.6:
        return "watch"
    if score < 72.6:
        return "medium"
    if score < 96.2:
        return "high"
    return "elevated"


def global_schema_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_consumer_lag_policies_for_request(items: list[ConsumerLagPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_global_schema_requests_from_policy(items: list[ConsumerLagPolicy]) -> list[GlobalSchemaRequest]:
    out: list[GlobalSchemaRequest] = []
    for item in items:
        derived = new_global_schema_request(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_global_schema_request(item: GlobalSchemaRequest) -> float:
    return consumer_lag_policy_weight(7, True)
