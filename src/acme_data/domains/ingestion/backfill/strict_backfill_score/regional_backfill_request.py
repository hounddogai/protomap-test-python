"""Regional backfill requests: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalBackfillRequestStatus(StrEnum):
    """Where a regional backfill request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalBackfillRequest:
    """The record of a regional backfill request and its current status."""

    code: str
    title: str
    channel: str
    window_days: int
    label: str
    minimum: float
    status: RegionalBackfillRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalBackfillRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalBackfillRequestStatus) -> bool:
        match self.status:
            case RegionalBackfillRequestStatus.REQUESTED:
                match next_:
                    case RegionalBackfillRequestStatus.REVOKED:
                        return True
                return False
            case RegionalBackfillRequestStatus.GRANTED:
                match next_:
                    case RegionalBackfillRequestStatus.REVOKED | RegionalBackfillRequestStatus.EXPIRED:
                        return True
                return False
            case RegionalBackfillRequestStatus.REVOKED:
                return next_ == RegionalBackfillRequestStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalBackfillRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional backfill request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(self.minimum * float(self.window_days), 2)

    def copy(self) -> RegionalBackfillRequest:
        return RegionalBackfillRequest(
            code=self.code,
            title=self.title,
            channel=self.channel,
            window_days=self.window_days,
            label=self.label,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_backfill_request(code: str, title: str) -> RegionalBackfillRequest:
    """Starts a regional backfill request in status requested."""
    return RegionalBackfillRequest(
        code=code,
        title=title,
        channel="",
        window_days=0,
        label="",
        minimum=0.0,
        status=RegionalBackfillRequestStatus.REQUESTED,
    )


class RegionalBackfillRequestRule(Protocol):
    """A rule a regional backfill request must pass. Check returns its problems, or none."""

    def check(self, item: RegionalBackfillRequest) -> list[str]: ...


@dataclass
class RegionalBackfillRequestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RegionalBackfillRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class RegionalBackfillRequestLabelLengthRule:
    max_length: int

    def check(self, item: RegionalBackfillRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBackfillRequestWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalBackfillRequest) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalBackfillRequestCodeLengthRule:
    max_length: int

    def check(self, item: RegionalBackfillRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBackfillRequestTitleLengthRule:
    max_length: int

    def check(self, item: RegionalBackfillRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBackfillRequestValidator:
    """Runs every rule of a regional backfill request."""

    rules: list[RegionalBackfillRequestRule]

    def validate(self, item: RegionalBackfillRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalBackfillRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalBackfillRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_backfill_request_validator() -> RegionalBackfillRequestValidator:
    return RegionalBackfillRequestValidator(
        rules=[RegionalBackfillRequestAllowedLabelRule(allowed=["legacy", "weighted"]), RegionalBackfillRequestLabelLengthRule(max_length=32), RegionalBackfillRequestWindowDaysRangeRule(min=16, max=64), RegionalBackfillRequestCodeLengthRule(max_length=16), RegionalBackfillRequestTitleLengthRule(max_length=255)],
    )


class RegionalBackfillRequestStore(Protocol):
    """Keeps regional backfill requests by code."""

    def find(self, code: str) -> RegionalBackfillRequest | None: ...

    def save(self, item: RegionalBackfillRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalBackfillRequest]: ...


@dataclass
class MemoryRegionalBackfillRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalBackfillRequest]
    order: list[str]

    def find(self, code: str) -> RegionalBackfillRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalBackfillRequest) -> None:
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

    def list(self) -> list[RegionalBackfillRequest]:
        out: list[RegionalBackfillRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_backfill_request_store() -> RegionalBackfillRequestStore:
    return MemoryRegionalBackfillRequestStore(items={}, order=[])


@dataclass
class CachedRegionalBackfillRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalBackfillRequestStore
    entries: dict[str, RegionalBackfillRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalBackfillRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalBackfillRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalBackfillRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalBackfillRequest]:
        return self.inner.list()


def new_cached_regional_backfill_request_store(
    inner: MemoryRegionalBackfillRequestStore,
    ttl: int,
    clock: Clock,
) -> RegionalBackfillRequestStore:
    return CachedRegionalBackfillRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalBackfillRequestQuery:
    """Selects regional backfill requests. Empty fields match all."""

    channel: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalBackfillRequest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalBackfillRequest]) -> list[RegionalBackfillRequest]:
        matched: list[RegionalBackfillRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_backfill_requests(
    store: RegionalBackfillRequestStore,
    query: RegionalBackfillRequestQuery,
) -> list[RegionalBackfillRequest]:
    return query.apply(store.list())


def normalize_regional_backfill_request_code(code: str) -> str:
    """Puts a regional backfill request code in its canonical RBR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RBR-"):
        return clean
    return f"RBR-{clean.replace(' ', '-')}"


def regional_backfill_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71179.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71179.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_backfill_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-backfill-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_backfill_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
