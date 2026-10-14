"""Scheduled throttle requests: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledThrottleRequestStatus(StrEnum):
    """Where a scheduled throttle request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledThrottleRequest:
    """The record of a scheduled throttle request and its current status."""

    code: str
    label: str
    visible: bool
    owner_id: str
    ratio: float
    ends_at: int
    status: ScheduledThrottleRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledThrottleRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledThrottleRequestStatus) -> bool:
        match self.status:
            case ScheduledThrottleRequestStatus.NEW:
                match next_:
                    case ScheduledThrottleRequestStatus.RUNNING | ScheduledThrottleRequestStatus.FAILED:
                        return True
                return False
            case ScheduledThrottleRequestStatus.QUEUED:
                match next_:
                    case ScheduledThrottleRequestStatus.RUNNING | ScheduledThrottleRequestStatus.FAILED:
                        return True
                return False
            case ScheduledThrottleRequestStatus.RUNNING:
                match next_:
                    case ScheduledThrottleRequestStatus.FAILED:
                        return True
                return False
            case ScheduledThrottleRequestStatus.DONE:
                match next_:
                    case ScheduledThrottleRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledThrottleRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled throttle request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(self.ratio * float(self.ends_at), 2)

    def copy(self) -> ScheduledThrottleRequest:
        return ScheduledThrottleRequest(
            code=self.code,
            label=self.label,
            visible=self.visible,
            owner_id=self.owner_id,
            ratio=self.ratio,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_throttle_request(code: str, label: str) -> ScheduledThrottleRequest:
    """Starts a scheduled throttle request in status new."""
    return ScheduledThrottleRequest(
        code=code,
        label=label,
        visible=False,
        owner_id="",
        ratio=0.0,
        ends_at=0,
        status=ScheduledThrottleRequestStatus.NEW,
    )


class ScheduledThrottleRequestRule(Protocol):
    """A rule a scheduled throttle request must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledThrottleRequest) -> list[str]: ...


@dataclass
class ScheduledThrottleRequestRatioRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledThrottleRequest) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ScheduledThrottleRequestCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledThrottleRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledThrottleRequestRequiredOwnerIdRule:
    message: str

    def check(self, item: ScheduledThrottleRequest) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledThrottleRequestValidator:
    """Runs every rule of a scheduled throttle request."""

    rules: list[ScheduledThrottleRequestRule]

    def validate(self, item: ScheduledThrottleRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledThrottleRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledThrottleRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_throttle_request_validator() -> ScheduledThrottleRequestValidator:
    return ScheduledThrottleRequestValidator(
        rules=[ScheduledThrottleRequestRatioRangeRule(min=5.3, max=2550.0), ScheduledThrottleRequestCodeLengthRule(max_length=64), ScheduledThrottleRequestRequiredOwnerIdRule(message="scheduled throttle request needs a value")],
    )


class ScheduledThrottleRequestStore(Protocol):
    """Keeps scheduled throttle requests by code."""

    def find(self, code: str) -> ScheduledThrottleRequest | None: ...

    def save(self, item: ScheduledThrottleRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledThrottleRequest]: ...


@dataclass
class MemoryScheduledThrottleRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledThrottleRequest]
    order: list[str]

    def find(self, code: str) -> ScheduledThrottleRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledThrottleRequest) -> None:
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

    def list(self) -> list[ScheduledThrottleRequest]:
        out: list[ScheduledThrottleRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_throttle_request_store() -> ScheduledThrottleRequestStore:
    return MemoryScheduledThrottleRequestStore(items={}, order=[])


@dataclass
class CachedScheduledThrottleRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledThrottleRequestStore
    entries: dict[str, ScheduledThrottleRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledThrottleRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledThrottleRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledThrottleRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledThrottleRequest]:
        return self.inner.list()


def new_cached_scheduled_throttle_request_store(
    inner: MemoryScheduledThrottleRequestStore,
    ttl: int,
    clock: Clock,
) -> ScheduledThrottleRequestStore:
    return CachedScheduledThrottleRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledThrottleRequestQuery:
    """Selects scheduled throttle requests. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledThrottleRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledThrottleRequest]) -> list[ScheduledThrottleRequest]:
        matched: list[ScheduledThrottleRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_throttle_requests(
    store: ScheduledThrottleRequestStore,
    query: ScheduledThrottleRequestQuery,
) -> list[ScheduledThrottleRequest]:
    return query.apply(store.list())


class ScheduledThrottleRequestStep(Protocol):
    """One step of the scheduled throttle request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledThrottleRequest, value: float) -> float: ...


@dataclass
class ScheduledThrottleRequestRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ScheduledThrottleRequest, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class LabelScheduledThrottleRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledThrottleRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduledThrottleRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledThrottleRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledThrottleRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledThrottleRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledThrottleRequestEngine:
    """Runs the scheduled throttle request steps in order and keeps a trace of each."""

    steps: list[ScheduledThrottleRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledThrottleRequest) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledThrottleRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_throttle_request_engine() -> ScheduledThrottleRequestEngine:
    return ScheduledThrottleRequestEngine(
        steps=[ScheduledThrottleRequestRatioOffsetAdjuster(weight=1.49), LabelScheduledThrottleRequestAdjuster(factors={"retail": 1.16}), TieredScheduledThrottleRequestAdjuster(bounds=[5468.0, 5598.0, 6879.0], rates=[1.12, 1.11, 0.99]), CapScheduledThrottleRequestAdjuster(cap=36323.0)],
        trace=[],
        floor=0.8,
        ceiling=45947.7,
    )


@dataclass
class ScheduledThrottleRequestReport:
    """Totals of scheduled throttle requests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_scheduled_throttle_request_report(
    title: str,
    items: list[ScheduledThrottleRequest],
    clock: Clock,
) -> ScheduledThrottleRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledThrottleRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledThrottleRequestManager:
    """Moves scheduled throttle requests through their life cycle and keeps a journal of what it did."""

    store: ScheduledThrottleRequestStore
    validator: ScheduledThrottleRequestValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledThrottleRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled throttle request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledThrottleRequestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled throttle request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledThrottleRequestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled throttle request {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_throttle_request_manager(
    store: ScheduledThrottleRequestStore,
    clock: Clock,
) -> ScheduledThrottleRequestManager:
    return ScheduledThrottleRequestManager(
        store=store,
        validator=default_scheduled_throttle_request_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_throttle_request_engine(),
    )


def probe_scheduled_throttle_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-throttle-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_throttle_request_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
