"""Regional sync run requests: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RegionalSyncRunRequestStatus(StrEnum):
    """Where a regional sync run request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalSyncRunRequest:
    """One regional sync run request, with what the planners need to act on it."""

    code: str
    name: str
    label: str
    reviewer: str
    weight: float
    updated_at: int
    partition: str
    score: float
    sample_rate: float
    status: RegionalSyncRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSyncRunRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalSyncRunRequestStatus) -> bool:
        match self.status:
            case RegionalSyncRunRequestStatus.IDLE:
                match next_:
                    case RegionalSyncRunRequestStatus.READY | RegionalSyncRunRequestStatus.DRAINING:
                        return True
                return False
            case RegionalSyncRunRequestStatus.WARMING:
                return next_ == RegionalSyncRunRequestStatus.DRAINING
            case RegionalSyncRunRequestStatus.READY:
                match next_:
                    case RegionalSyncRunRequestStatus.STOPPED:
                        return True
                return False
            case RegionalSyncRunRequestStatus.DRAINING:
                match next_:
                    case RegionalSyncRunRequestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalSyncRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional sync run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(self.sample_rate + float(self.updated_at), 2)

    def copy(self) -> RegionalSyncRunRequest:
        return RegionalSyncRunRequest(
            code=self.code,
            name=self.name,
            label=self.label,
            reviewer=self.reviewer,
            weight=self.weight,
            updated_at=self.updated_at,
            partition=self.partition,
            score=self.score,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_sync_run_request(code: str, name: str) -> RegionalSyncRunRequest:
    """Starts a regional sync run request in status idle."""
    return RegionalSyncRunRequest(
        code=code,
        name=name,
        label="",
        reviewer="",
        weight=0.0,
        updated_at=0,
        partition="",
        score=0.0,
        sample_rate=0.0,
        status=RegionalSyncRunRequestStatus.IDLE,
    )


class RegionalSyncRunRequestRule(Protocol):
    """A rule a regional sync run request must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSyncRunRequest) -> list[str]: ...


@dataclass
class RegionalSyncRunRequestCodeLengthRule:
    max_length: int

    def check(self, item: RegionalSyncRunRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSyncRunRequestRequiredCodeRule:
    message: str

    def check(self, item: RegionalSyncRunRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSyncRunRequestUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalSyncRunRequest) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalSyncRunRequestLabelLengthRule:
    max_length: int

    def check(self, item: RegionalSyncRunRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSyncRunRequestValidator:
    """Runs every rule of a regional sync run request."""

    rules: list[RegionalSyncRunRequestRule]

    def validate(self, item: RegionalSyncRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalSyncRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSyncRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_sync_run_request_validator() -> RegionalSyncRunRequestValidator:
    return RegionalSyncRunRequestValidator(
        rules=[RegionalSyncRunRequestCodeLengthRule(max_length=64), RegionalSyncRunRequestRequiredCodeRule(message="regional sync run request needs an entry"), RegionalSyncRunRequestUpdatedAtRangeRule(min=64, max=80), RegionalSyncRunRequestLabelLengthRule(max_length=120)],
    )


class RegionalSyncRunRequestStore(Protocol):
    """Keeps regional sync run requests by code."""

    def find(self, code: str) -> RegionalSyncRunRequest | None: ...

    def save(self, item: RegionalSyncRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSyncRunRequest]: ...


@dataclass
class MemoryRegionalSyncRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSyncRunRequest]
    order: list[str]

    def find(self, code: str) -> RegionalSyncRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSyncRunRequest) -> None:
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

    def list(self) -> list[RegionalSyncRunRequest]:
        out: list[RegionalSyncRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_sync_run_request_store() -> RegionalSyncRunRequestStore:
    return MemoryRegionalSyncRunRequestStore(items={}, order=[])


@dataclass
class CachedRegionalSyncRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSyncRunRequestStore
    entries: dict[str, RegionalSyncRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSyncRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSyncRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSyncRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSyncRunRequest]:
        return self.inner.list()


def new_cached_regional_sync_run_request_store(
    inner: MemoryRegionalSyncRunRequestStore,
    ttl: int,
    clock: Clock,
) -> RegionalSyncRunRequestStore:
    return CachedRegionalSyncRunRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSyncRunRequestQuery:
    """Selects regional sync run requests. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSyncRunRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSyncRunRequest]) -> list[RegionalSyncRunRequest]:
        matched: list[RegionalSyncRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_sync_run_requests(
    store: RegionalSyncRunRequestStore,
    query: RegionalSyncRunRequestQuery,
) -> list[RegionalSyncRunRequest]:
    return query.apply(store.list())


class RegionalSyncRunRequestAdjuster(Protocol):
    """One step of the regional sync run request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSyncRunRequest, value: float) -> float: ...


@dataclass
class RoundingRegionalSyncRunRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalSyncRunRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalSyncRunRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalSyncRunRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRegionalSyncRunRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalSyncRunRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalSyncRunRequestEngine:
    """Runs the regional sync run request steps in order and keeps a trace of each."""

    steps: list[RegionalSyncRunRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalSyncRunRequest) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[RegionalSyncRunRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_sync_run_request_engine(flags: Registry) -> RegionalSyncRunRequestEngine:
    return RegionalSyncRunRequestEngine(
        steps=[RoundingRegionalSyncRunRequestAdjuster(step=5.0), PercentRegionalSyncRunRequestAdjuster(percent=0.2), FlaggedRegionalSyncRunRequestAdjuster(flags=flags, flag="regional-sync-run-request-fallback", percent=-9.9)],
        trace=[],
        floor=4.7,
        ceiling=1340.4,
    )


@dataclass
class RegionalSyncRunRequestView:
    """How screens and exports show a regional sync run request."""

    code_text: str
    name: str
    label: str
    reviewer: str
    weight: str
    updated_at_text: str
    partition: str
    score: str
    sample_rate: str
    status_label: str


def to_regional_sync_run_request_view(item: RegionalSyncRunRequest) -> RegionalSyncRunRequestView:
    return RegionalSyncRunRequestView(
        code_text=truncate(item.code, 40),
        name=item.name,
        label=item.label,
        reviewer=item.reviewer,
        weight=format(item.weight, ".2f"),
        updated_at_text=str(item.updated_at),
        partition=item.partition,
        score=format(item.score, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_sync_run_request_views(items: list[RegionalSyncRunRequest]) -> list[RegionalSyncRunRequestView]:
    views: list[RegionalSyncRunRequestView] = []
    for item in items:
        views.append(to_regional_sync_run_request_view(item))
    return views


def sum_regional_sync_run_request_view(view: RegionalSyncRunRequestView) -> float:
    parsed_weight = float(view.weight)
    parsed_updated_at = int(view.updated_at_text)
    parsed_score = float(view.score)
    return parsed_weight + float(parsed_updated_at) + parsed_score


@dataclass
class RegionalSyncRunRequestService:
    """Moves regional sync run requests through their life cycle and keeps a journal of what it did."""

    store: RegionalSyncRunRequestStore
    validator: RegionalSyncRunRequestValidator
    clock: Clock
    journal: list[str]
    engine: RegionalSyncRunRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run request {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalSyncRunRequestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalSyncRunRequestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run request {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_regional_sync_run_request_service(
    store: RegionalSyncRunRequestStore,
    clock: Clock,
    flags: Registry,
) -> RegionalSyncRunRequestService:
    return RegionalSyncRunRequestService(
        store=store,
        validator=default_regional_sync_run_request_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_sync_run_request_engine(flags),
    )


def regional_sync_run_request_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def regional_sync_run_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_sync_run_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43783.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43783.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_regional_sync_run_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
