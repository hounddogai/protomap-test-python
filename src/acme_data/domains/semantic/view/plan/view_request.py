"""View requests: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ViewRequestStatus(StrEnum):
    """Where a view request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ViewRequest:
    """A view request. Its code is unique within a tenant."""

    code: str
    label: str
    batch_size: int
    version: int
    window_days: int
    contact_email: str
    floor_value: float
    job_id: str
    threshold: float
    ends_at: int
    active: bool
    status: ViewRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ViewRequestStatus) -> bool:
        match self.status:
            case ViewRequestStatus.PROPOSED:
                match next_:
                    case ViewRequestStatus.WITHDRAWN:
                        return True
                return False
            case ViewRequestStatus.APPROVED:
                match next_:
                    case ViewRequestStatus.REJECTED | ViewRequestStatus.WITHDRAWN:
                        return True
                return False
            case ViewRequestStatus.REJECTED:
                return next_ == ViewRequestStatus.WITHDRAWN
        return False

    def move_to(self, next_: ViewRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.batch_size) * self.floor_value, 2)

    def copy(self) -> ViewRequest:
        return ViewRequest(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            version=self.version,
            window_days=self.window_days,
            contact_email=self.contact_email,
            floor_value=self.floor_value,
            job_id=self.job_id,
            threshold=self.threshold,
            ends_at=self.ends_at,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_view_request(code: str, label: str) -> ViewRequest:
    """Starts a view request in status proposed."""
    return ViewRequest(
        code=code,
        label=label,
        batch_size=0,
        version=0,
        window_days=0,
        contact_email="",
        floor_value=0.0,
        job_id="",
        threshold=0.0,
        ends_at=0,
        active=False,
        status=ViewRequestStatus.PROPOSED,
    )


class ViewRequestRule(Protocol):
    """A rule a view request must pass. Check returns its problems, or none."""

    def check(self, item: ViewRequest) -> list[str]: ...


@dataclass
class ViewRequestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ViewRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ViewRequestFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ViewRequest) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ViewRequestVersionRangeRule:
    min: int
    max: int

    def check(self, item: ViewRequest) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewRequestJobIdLengthRule:
    max_length: int

    def check(self, item: ViewRequest) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewRequestValidator:
    """Runs every rule of a view request."""

    rules: list[ViewRequestRule]

    def validate(self, item: ViewRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_request_validator() -> ViewRequestValidator:
    return ViewRequestValidator(
        rules=[ViewRequestAllowedLabelRule(allowed=["regional"]), ViewRequestFloorValueRangeRule(min=2.4, max=2809.6), ViewRequestVersionRangeRule(min=16, max=120), ViewRequestJobIdLengthRule(max_length=80)],
    )


class ViewRequestStore(Protocol):
    """Keeps view requests by code."""

    def find(self, code: str) -> ViewRequest | None: ...

    def save(self, item: ViewRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewRequest]: ...


@dataclass
class MemoryViewRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewRequest]
    order: list[str]

    def find(self, code: str) -> ViewRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewRequest) -> None:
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

    def list(self) -> list[ViewRequest]:
        out: list[ViewRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_request_store() -> ViewRequestStore:
    return MemoryViewRequestStore(items={}, order=[])


@dataclass
class CachedViewRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewRequestStore
    entries: dict[str, ViewRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewRequest]:
        return self.inner.list()


def new_cached_view_request_store(inner: MemoryViewRequestStore, ttl: int, clock: Clock) -> ViewRequestStore:
    return CachedViewRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewRequestQuery:
    """Selects view requests. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewRequest]) -> list[ViewRequest]:
        matched: list[ViewRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_requests(store: ViewRequestStore, query: ViewRequestQuery) -> list[ViewRequest]:
    return query.apply(store.list())


class ViewRequestFactor(Protocol):
    """One step of the view request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewRequest, value: float) -> float: ...


@dataclass
class RoundingViewRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumViewRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelViewRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ViewRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ViewRequestEngine:
    """Runs the view request steps in order and keeps a trace of each."""

    steps: list[ViewRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ViewRequest) -> float:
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

    def evaluate_all(self, items: list[ViewRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_view_request_engine() -> ViewRequestEngine:
    return ViewRequestEngine(
        steps=[RoundingViewRequestAdjuster(step=0.25), MinimumViewRequestAdjuster(minimum=8.2), LabelViewRequestAdjuster(factors={"retail": 0.85, "south": 0.92})],
        trace=[],
        floor=1.1,
        ceiling=80114.6,
    )


@dataclass
class ViewRequestView:
    """How screens and exports show a view request."""

    code: str
    label_text: str
    batch_size: str
    version: str
    window_days: str
    contact_email: str
    floor_value: str
    job_id: str
    threshold: str
    ends_at_text: str
    active_text: str
    status_label: str


def to_view_request_view(item: ViewRequest) -> ViewRequestView:
    return ViewRequestView(
        code=item.code,
        label_text=item.label,
        batch_size=str(item.batch_size),
        version=str(item.version),
        window_days=str(item.window_days),
        contact_email=item.contact_email,
        floor_value=format(item.floor_value, ".2f"),
        job_id=item.job_id,
        threshold=format(item.threshold, ".2f"),
        ends_at_text=str(item.ends_at),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_view_request_views(items: list[ViewRequest]) -> list[ViewRequestView]:
    views: list[ViewRequestView] = []
    for item in items:
        views.append(to_view_request_view(item))
    return views


def sum_view_request_view(view: ViewRequestView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_version = int(view.version)
    parsed_window_days = int(view.window_days)
    return float(parsed_batch_size) + float(parsed_version) + float(parsed_window_days)


@dataclass
class ViewRequestCoordinator:
    """Moves view requests through their life cycle and keeps a journal of what it did."""

    store: ViewRequestStore
    validator: ViewRequestValidator
    clock: Clock
    journal: list[str]
    engine: ViewRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewRequestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewRequestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view request {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_view_request_coordinator(store: ViewRequestStore, clock: Clock) -> ViewRequestCoordinator:
    return ViewRequestCoordinator(
        store=store,
        validator=default_view_request_validator(),
        clock=clock,
        journal=[],
        engine=default_view_request_engine(),
    )


def view_request_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def view_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65718.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65718.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_view_request(score: float) -> str:
    """Names the band a view request score falls in."""
    if score < 51.6:
        return "watch"
    if score < 66.0:
        return "high"
    if score < 81.0:
        return "minimal"
    if score < 94.4:
        return "elevated"
    return "low"


def merge_view_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
