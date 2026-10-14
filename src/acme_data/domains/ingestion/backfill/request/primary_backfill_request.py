"""Primary backfill requests: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryBackfillRequestStatus(StrEnum):
    """Where a primary backfill request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryBackfillRequest:
    """The record of a primary backfill request and its current status."""

    code: str
    label: str
    starts_at: int
    null_ratio: float
    approved: bool
    created_at: int
    ends_at: int
    margin: float
    model_id: str
    visible: bool
    dataset_id: str
    status: PrimaryBackfillRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryBackfillRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryBackfillRequestStatus) -> bool:
        match self.status:
            case PrimaryBackfillRequestStatus.NEW:
                return next_ == PrimaryBackfillRequestStatus.QUEUED or next_ == PrimaryBackfillRequestStatus.FAILED
            case PrimaryBackfillRequestStatus.QUEUED:
                match next_:
                    case PrimaryBackfillRequestStatus.FAILED:
                        return True
                return False
            case PrimaryBackfillRequestStatus.RUNNING:
                return next_ == PrimaryBackfillRequestStatus.FAILED
            case PrimaryBackfillRequestStatus.DONE:
                match next_:
                    case PrimaryBackfillRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryBackfillRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary backfill request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(self.null_ratio + float(self.created_at), 2)

    def copy(self) -> PrimaryBackfillRequest:
        return PrimaryBackfillRequest(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            null_ratio=self.null_ratio,
            approved=self.approved,
            created_at=self.created_at,
            ends_at=self.ends_at,
            margin=self.margin,
            model_id=self.model_id,
            visible=self.visible,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_backfill_request(code: str, label: str) -> PrimaryBackfillRequest:
    """Starts a primary backfill request in status new."""
    return PrimaryBackfillRequest(
        code=code,
        label=label,
        starts_at=0,
        null_ratio=0.0,
        approved=False,
        created_at=0,
        ends_at=0,
        margin=0.0,
        model_id="",
        visible=False,
        dataset_id="",
        status=PrimaryBackfillRequestStatus.NEW,
    )


class PrimaryBackfillRequestRule(Protocol):
    """A rule a primary backfill request must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryBackfillRequest) -> list[str]: ...


@dataclass
class PrimaryBackfillRequestCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryBackfillRequest) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryBackfillRequestDatasetIdLengthRule:
    max_length: int

    def check(self, item: PrimaryBackfillRequest) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBackfillRequestAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: PrimaryBackfillRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is too long"]
        return []


@dataclass
class PrimaryBackfillRequestNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryBackfillRequest) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryBackfillRequestRequiredDatasetIdRule:
    message: str

    def check(self, item: PrimaryBackfillRequest) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryBackfillRequestWindowRule:
    max_span: int

    def check(self, item: PrimaryBackfillRequest) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class PrimaryBackfillRequestValidator:
    """Runs every rule of a primary backfill request."""

    rules: list[PrimaryBackfillRequestRule]

    def validate(self, item: PrimaryBackfillRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryBackfillRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryBackfillRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_backfill_request_validator() -> PrimaryBackfillRequestValidator:
    return PrimaryBackfillRequestValidator(
        rules=[PrimaryBackfillRequestCreatedAtRangeRule(min=3600, max=86400), PrimaryBackfillRequestDatasetIdLengthRule(max_length=32), PrimaryBackfillRequestAllowedDatasetIdRule(allowed=[]), PrimaryBackfillRequestNullRatioRangeRule(min=5.4, max=962.3), PrimaryBackfillRequestRequiredDatasetIdRule(message="primary backfill request needs a value"), PrimaryBackfillRequestWindowRule(max_span=64)],
    )


class PrimaryBackfillRequestStore(Protocol):
    """Keeps primary backfill requests by code."""

    def find(self, code: str) -> PrimaryBackfillRequest | None: ...

    def save(self, item: PrimaryBackfillRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryBackfillRequest]: ...


@dataclass
class MemoryPrimaryBackfillRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryBackfillRequest]
    order: list[str]

    def find(self, code: str) -> PrimaryBackfillRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryBackfillRequest) -> None:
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

    def list(self) -> list[PrimaryBackfillRequest]:
        out: list[PrimaryBackfillRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_backfill_request_store() -> PrimaryBackfillRequestStore:
    return MemoryPrimaryBackfillRequestStore(items={}, order=[])


@dataclass
class CachedPrimaryBackfillRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryBackfillRequestStore
    entries: dict[str, PrimaryBackfillRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryBackfillRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryBackfillRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryBackfillRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryBackfillRequest]:
        return self.inner.list()


def new_cached_primary_backfill_request_store(
    inner: MemoryPrimaryBackfillRequestStore,
    ttl: int,
    clock: Clock,
) -> PrimaryBackfillRequestStore:
    return CachedPrimaryBackfillRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryBackfillRequestQuery:
    """Selects primary backfill requests. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryBackfillRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryBackfillRequest]) -> list[PrimaryBackfillRequest]:
        matched: list[PrimaryBackfillRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_backfill_requests(
    store: PrimaryBackfillRequestStore,
    query: PrimaryBackfillRequestQuery,
) -> list[PrimaryBackfillRequest]:
    return query.apply(store.list())


class PrimaryBackfillRequestModifier(Protocol):
    """One step of the primary backfill request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryBackfillRequest, value: float) -> float: ...


@dataclass
class PrimaryBackfillRequestEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: PrimaryBackfillRequest, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumPrimaryBackfillRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryBackfillRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPrimaryBackfillRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryBackfillRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelPrimaryBackfillRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryBackfillRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryBackfillRequestEngine:
    """Runs the primary backfill request steps in order and keeps a trace of each."""

    steps: list[PrimaryBackfillRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryBackfillRequest) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[PrimaryBackfillRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_backfill_request_engine() -> PrimaryBackfillRequestEngine:
    return PrimaryBackfillRequestEngine(
        steps=[PrimaryBackfillRequestEndsAtOffsetAdjuster(weight=0.54), MinimumPrimaryBackfillRequestAdjuster(minimum=27.8), CapPrimaryBackfillRequestAdjuster(cap=17617.0), LabelPrimaryBackfillRequestAdjuster(factors={"east": 1.21, "south": 1.1})],
        trace=[],
        floor=1.0,
        ceiling=36573.7,
    )


@dataclass
class PrimaryBackfillRequestView:
    """How screens and exports show a primary backfill request."""

    code_text: str
    label_text: str
    starts_at: str
    null_ratio: str
    approved_text: str
    created_at: str
    ends_at: str
    margin_text: str
    model_id_text: str
    visible: str
    dataset_id_text: str
    status_label: str


def to_primary_backfill_request_view(item: PrimaryBackfillRequest) -> PrimaryBackfillRequestView:
    return PrimaryBackfillRequestView(
        code_text=item.code,
        label_text=item.label,
        starts_at=str(item.starts_at),
        null_ratio=format(item.null_ratio, ".2f"),
        approved_text=f"{item.approved}",
        created_at=str(item.created_at),
        ends_at=str(item.ends_at),
        margin_text=format(item.margin, ".2f"),
        model_id_text=item.model_id,
        visible=f"{item.visible}",
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_primary_backfill_request_views(items: list[PrimaryBackfillRequest]) -> list[PrimaryBackfillRequestView]:
    views: list[PrimaryBackfillRequestView] = []
    for item in items:
        views.append(to_primary_backfill_request_view(item))
    return views


def sum_primary_backfill_request_view(view: PrimaryBackfillRequestView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_null_ratio = float(view.null_ratio)
    parsed_created_at = int(view.created_at)
    return float(parsed_starts_at) + parsed_null_ratio + float(parsed_created_at)


@dataclass
class PrimaryBackfillRequestCoordinator:
    """Moves primary backfill requests through their life cycle and keeps a journal of what it did."""

    store: PrimaryBackfillRequestStore
    validator: PrimaryBackfillRequestValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryBackfillRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary backfill request {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryBackfillRequestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary backfill request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryBackfillRequestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary backfill request {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_backfill_request_coordinator(
    store: PrimaryBackfillRequestStore,
    clock: Clock,
) -> PrimaryBackfillRequestCoordinator:
    return PrimaryBackfillRequestCoordinator(
        store=store,
        validator=default_primary_backfill_request_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_backfill_request_engine(),
    )


def probe_primary_backfill_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-backfill-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_backfill_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96438.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96438.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_backfill_request_code(code: str) -> str:
    """Puts a primary backfill request code in its canonical PBR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PBR-"):
        return clean
    return f"PBR-{clean.replace(' ', '-')}"


def primary_backfill_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
