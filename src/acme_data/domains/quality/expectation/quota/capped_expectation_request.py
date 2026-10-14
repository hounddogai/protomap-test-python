"""Capped expectation requests: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedExpectationRequestStatus(StrEnum):
    """Where a capped expectation request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedExpectationRequest:
    """One capped expectation request, with what the planners need to act on it."""

    code: str
    name: str
    attributes: dict[str, str]
    column: str
    model_id: str
    label: str
    threshold: float
    channel: str
    accuracy: float
    status: CappedExpectationRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExpectationRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedExpectationRequestStatus) -> bool:
        match self.status:
            case CappedExpectationRequestStatus.OPEN:
                match next_:
                    case CappedExpectationRequestStatus.RESOLVED | CappedExpectationRequestStatus.ARCHIVED:
                        return True
                return False
            case CappedExpectationRequestStatus.IN_REVIEW:
                match next_:
                    case CappedExpectationRequestStatus.ARCHIVED:
                        return True
                return False
            case CappedExpectationRequestStatus.RESOLVED:
                match next_:
                    case CappedExpectationRequestStatus.REOPENED | CappedExpectationRequestStatus.ARCHIVED:
                        return True
                return False
            case CappedExpectationRequestStatus.REOPENED:
                return next_ == CappedExpectationRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedExpectationRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped expectation request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped expectation request'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_volume(self) -> float:
        return round(self.accuracy + self.threshold, 2)

    def copy(self) -> CappedExpectationRequest:
        return CappedExpectationRequest(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            column=self.column,
            model_id=self.model_id,
            label=self.label,
            threshold=self.threshold,
            channel=self.channel,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_expectation_request(code: str, name: str) -> CappedExpectationRequest:
    """Starts a capped expectation request in status open."""
    return CappedExpectationRequest(
        code=code,
        name=name,
        attributes={},
        column="",
        model_id="",
        label="",
        threshold=0.0,
        channel="",
        accuracy=0.0,
        status=CappedExpectationRequestStatus.OPEN,
    )


class CappedExpectationRequestRule(Protocol):
    """A rule a capped expectation request must pass. Check returns its problems, or none."""

    def check(self, item: CappedExpectationRequest) -> list[str]: ...


@dataclass
class CappedExpectationRequestRequiredColumnRule:
    message: str

    def check(self, item: CappedExpectationRequest) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExpectationRequestCodePrefixRule:
    prefix: str

    def check(self, item: CappedExpectationRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedExpectationRequestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: CappedExpectationRequest) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class CappedExpectationRequestValidator:
    """Runs every rule of a capped expectation request."""

    rules: list[CappedExpectationRequestRule]

    def validate(self, item: CappedExpectationRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedExpectationRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExpectationRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_expectation_request_validator() -> CappedExpectationRequestValidator:
    return CappedExpectationRequestValidator(
        rules=[CappedExpectationRequestRequiredColumnRule(message="capped expectation request needs a value"), CappedExpectationRequestCodePrefixRule(prefix="Q"), CappedExpectationRequestThresholdRangeRule(min=5.0, max=488.9)],
    )


class CappedExpectationRequestStore(Protocol):
    """Keeps capped expectation requests by code."""

    def find(self, code: str) -> CappedExpectationRequest | None: ...

    def save(self, item: CappedExpectationRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExpectationRequest]: ...


@dataclass
class MemoryCappedExpectationRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExpectationRequest]
    order: list[str]

    def find(self, code: str) -> CappedExpectationRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExpectationRequest) -> None:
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

    def list(self) -> list[CappedExpectationRequest]:
        out: list[CappedExpectationRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_expectation_request_store() -> CappedExpectationRequestStore:
    return MemoryCappedExpectationRequestStore(items={}, order=[])


@dataclass
class CachedCappedExpectationRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExpectationRequestStore
    entries: dict[str, CappedExpectationRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExpectationRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExpectationRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExpectationRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExpectationRequest]:
        return self.inner.list()


def new_cached_capped_expectation_request_store(
    inner: MemoryCappedExpectationRequestStore,
    ttl: int,
    clock: Clock,
) -> CappedExpectationRequestStore:
    return CachedCappedExpectationRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExpectationRequestQuery:
    """Selects capped expectation requests. Empty fields match all."""

    channel: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExpectationRequest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExpectationRequest]) -> list[CappedExpectationRequest]:
        matched: list[CappedExpectationRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_expectation_requests(
    store: CappedExpectationRequestStore,
    query: CappedExpectationRequestQuery,
) -> list[CappedExpectationRequest]:
    return query.apply(store.list())


@dataclass
class CappedExpectationRequestReport:
    """Totals of capped expectation requests by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_capped_expectation_request_report(
    title: str,
    items: list[CappedExpectationRequest],
    clock: Clock,
) -> CappedExpectationRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedExpectationRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedExpectationRequestCoordinator:
    """Moves capped expectation requests through their life cycle and keeps a journal of what it did."""

    store: CappedExpectationRequestStore
    validator: CappedExpectationRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped expectation request {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedExpectationRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped expectation request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedExpectationRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_capped_expectation_request_coordinator(
    store: CappedExpectationRequestStore,
    clock: Clock,
) -> CappedExpectationRequestCoordinator:
    return CappedExpectationRequestCoordinator(
        store=store,
        validator=default_capped_expectation_request_validator(),
        clock=clock,
        journal=[],
    )


def probe_capped_expectation_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-expectation-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_expectation_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71685.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71685.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_capped_expectation_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
