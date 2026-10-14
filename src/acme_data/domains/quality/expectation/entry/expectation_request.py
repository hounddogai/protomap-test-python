"""Expectation requests: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ExpectationRequestStatus(StrEnum):
    """Where a expectation request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExpectationRequest:
    """A expectation request as the expectation team keeps it."""

    code: str
    title: str
    active: bool
    amount: float
    sample_rate: float
    visible: bool
    margin: float
    drift: float
    status: ExpectationRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExpectationRequestStatus) -> bool:
        match self.status:
            case ExpectationRequestStatus.OPEN:
                return next_ == ExpectationRequestStatus.IN_REVIEW or next_ == ExpectationRequestStatus.RESOLVED
            case ExpectationRequestStatus.IN_REVIEW:
                return next_ == ExpectationRequestStatus.RESOLVED or next_ == ExpectationRequestStatus.REOPENED
            case ExpectationRequestStatus.RESOLVED:
                match next_:
                    case ExpectationRequestStatus.REOPENED | ExpectationRequestStatus.ARCHIVED:
                        return True
                return False
            case ExpectationRequestStatus.REOPENED:
                return next_ == ExpectationRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: ExpectationRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_load(self) -> float:
        return round(self.amount - self.margin, 2)

    def copy(self) -> ExpectationRequest:
        return ExpectationRequest(
            code=self.code,
            title=self.title,
            active=self.active,
            amount=self.amount,
            sample_rate=self.sample_rate,
            visible=self.visible,
            margin=self.margin,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_expectation_request(code: str, title: str) -> ExpectationRequest:
    """Starts a expectation request in status open."""
    return ExpectationRequest(
        code=code,
        title=title,
        active=False,
        amount=0.0,
        sample_rate=0.0,
        visible=False,
        margin=0.0,
        drift=0.0,
        status=ExpectationRequestStatus.OPEN,
    )


class ExpectationRequestRule(Protocol):
    """A rule a expectation request must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationRequest) -> list[str]: ...


@dataclass
class ExpectationRequestRequiredCodeRule:
    message: str

    def check(self, item: ExpectationRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationRequestCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationRequestTitleLengthRule:
    max_length: int

    def check(self, item: ExpectationRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationRequestCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationRequestActiveGuardRule:
    limit: float

    def check(self, item: ExpectationRequest) -> list[str]:
        if item.active and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while active"]
        return []


@dataclass
class ExpectationRequestRequiredTitleRule:
    message: str

    def check(self, item: ExpectationRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationRequestValidator:
    """Runs every rule of a expectation request."""

    rules: list[ExpectationRequestRule]

    def validate(self, item: ExpectationRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_request_validator() -> ExpectationRequestValidator:
    return ExpectationRequestValidator(
        rules=[ExpectationRequestRequiredCodeRule(message="expectation request needs an entry"), ExpectationRequestCodePrefixRule(prefix="Q"), ExpectationRequestTitleLengthRule(max_length=64), ExpectationRequestCodeLengthRule(max_length=32), ExpectationRequestActiveGuardRule(limit=6.1), ExpectationRequestRequiredTitleRule(message="expectation request needs a value")],
    )


class ExpectationRequestStore(Protocol):
    """Keeps expectation requests by code."""

    def find(self, code: str) -> ExpectationRequest | None: ...

    def save(self, item: ExpectationRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationRequest]: ...


@dataclass
class MemoryExpectationRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationRequest]
    order: list[str]

    def find(self, code: str) -> ExpectationRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationRequest) -> None:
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

    def list(self) -> list[ExpectationRequest]:
        out: list[ExpectationRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_request_store() -> ExpectationRequestStore:
    return MemoryExpectationRequestStore(items={}, order=[])


@dataclass
class CachedExpectationRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationRequestStore
    entries: dict[str, ExpectationRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationRequest]:
        return self.inner.list()


def new_cached_expectation_request_store(
    inner: MemoryExpectationRequestStore,
    ttl: int,
    clock: Clock,
) -> ExpectationRequestStore:
    return CachedExpectationRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationRequestQuery:
    """Selects expectation requests. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationRequest]) -> list[ExpectationRequest]:
        matched: list[ExpectationRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_requests(
    store: ExpectationRequestStore,
    query: ExpectationRequestQuery,
) -> list[ExpectationRequest]:
    return query.apply(store.list())


class ExpectationRequestFactor(Protocol):
    """One step of the expectation request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationRequest, value: float) -> float: ...


@dataclass
class RoundingExpectationRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedExpectationRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExpectationRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExpectationRequestSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ExpectationRequest, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CapExpectationRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExpectationRequestEngine:
    """Runs the expectation request steps in order and keeps a trace of each."""

    steps: list[ExpectationRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExpectationRequest) -> float:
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

    def evaluate_all(self, items: list[ExpectationRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_expectation_request_engine(flags: Registry) -> ExpectationRequestEngine:
    return ExpectationRequestEngine(
        steps=[RoundingExpectationRequestAdjuster(step=1.0), FlaggedExpectationRequestAdjuster(flags=flags, flag="expectation-request-seasonal", percent=-4.3), MinimumExpectationRequestAdjuster(minimum=14.0), ExpectationRequestSampleRateOffsetAdjuster(weight=0.82), CapExpectationRequestAdjuster(cap=22357.0)],
        trace=[],
        floor=4.6,
        ceiling=64216.2,
    )


@dataclass
class ExpectationRequestView:
    """How screens and exports show a expectation request."""

    code_text: str
    title_text: str
    active: str
    amount_text: str
    sample_rate: str
    visible_text: str
    margin_text: str
    drift: str
    status_label: str


def to_expectation_request_view(item: ExpectationRequest) -> ExpectationRequestView:
    return ExpectationRequestView(
        code_text=item.code,
        title_text=truncate(item.title, 120),
        active=f"{item.active}",
        amount_text=format(item.amount, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        visible_text=f"{item.visible}",
        margin_text=format(item.margin, ".2f"),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_request_views(items: list[ExpectationRequest]) -> list[ExpectationRequestView]:
    views: list[ExpectationRequestView] = []
    for item in items:
        views.append(to_expectation_request_view(item))
    return views


def sum_expectation_request_view(view: ExpectationRequestView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_margin = float(view.margin_text)
    return parsed_amount + parsed_sample_rate + parsed_margin


@dataclass
class ExpectationRequestCoordinator:
    """Moves expectation requests through their life cycle and keeps a journal of what it did."""

    store: ExpectationRequestStore
    validator: ExpectationRequestValidator
    clock: Clock
    journal: list[str]
    engine: ExpectationRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation request {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_expectation_request_coordinator(
    store: ExpectationRequestStore,
    clock: Clock,
    flags: Registry,
) -> ExpectationRequestCoordinator:
    return ExpectationRequestCoordinator(
        store=store,
        validator=default_expectation_request_validator(),
        clock=clock,
        journal=[],
        engine=default_expectation_request_engine(flags),
    )


def expectation_request_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def expectation_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1951.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1951.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_expectation_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
