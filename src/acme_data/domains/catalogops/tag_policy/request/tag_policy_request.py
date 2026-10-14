"""Tag policy requests: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TagPolicyRequestStatus(StrEnum):
    """Where a tag policy request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TagPolicyRequest:
    """A tag policy request. Its code is unique within a tenant."""

    code: str
    title: str
    dataset_id: str
    channel: str
    external_ref: str
    quantity: int
    status: TagPolicyRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyRequestStatus) -> bool:
        match self.status:
            case TagPolicyRequestStatus.NEW:
                match next_:
                    case TagPolicyRequestStatus.RUNNING:
                        return True
                return False
            case TagPolicyRequestStatus.QUEUED:
                return next_ == TagPolicyRequestStatus.RUNNING or next_ == TagPolicyRequestStatus.DONE
            case TagPolicyRequestStatus.RUNNING:
                return next_ == TagPolicyRequestStatus.DONE or next_ == TagPolicyRequestStatus.FAILED
            case TagPolicyRequestStatus.DONE:
                match next_:
                    case TagPolicyRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> TagPolicyRequest:
        return TagPolicyRequest(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            channel=self.channel,
            external_ref=self.external_ref,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tag_policy_request(code: str, title: str) -> TagPolicyRequest:
    """Starts a tag policy request in status new."""
    return TagPolicyRequest(
        code=code,
        title=title,
        dataset_id="",
        channel="",
        external_ref="",
        quantity=0,
        status=TagPolicyRequestStatus.NEW,
    )


class TagPolicyRequestRule(Protocol):
    """A rule a tag policy request must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyRequest) -> list[str]: ...


@dataclass
class TagPolicyRequestRequiredChannelRule:
    message: str

    def check(self, item: TagPolicyRequest) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyRequestQuantityRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyRequest) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyRequestRequiredTitleRule:
    message: str

    def check(self, item: TagPolicyRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyRequestTitleLengthRule:
    max_length: int

    def check(self, item: TagPolicyRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyRequestCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyRequestValidator:
    """Runs every rule of a tag policy request."""

    rules: list[TagPolicyRequestRule]

    def validate(self, item: TagPolicyRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_request_validator() -> TagPolicyRequestValidator:
    return TagPolicyRequestValidator(
        rules=[TagPolicyRequestRequiredChannelRule(message="tag policy request needs this field"), TagPolicyRequestQuantityRangeRule(min=1000, max=3600), TagPolicyRequestRequiredTitleRule(message="tag policy request needs this field"), TagPolicyRequestTitleLengthRule(max_length=3600), TagPolicyRequestCodePrefixRule(prefix="X")],
    )


class TagPolicyRequestStore(Protocol):
    """Keeps tag policy requests by code."""

    def find(self, code: str) -> TagPolicyRequest | None: ...

    def save(self, item: TagPolicyRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyRequest]: ...


@dataclass
class MemoryTagPolicyRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyRequest]
    order: list[str]

    def find(self, code: str) -> TagPolicyRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyRequest) -> None:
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

    def list(self) -> list[TagPolicyRequest]:
        out: list[TagPolicyRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_request_store() -> TagPolicyRequestStore:
    return MemoryTagPolicyRequestStore(items={}, order=[])


@dataclass
class CachedTagPolicyRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyRequestStore
    entries: dict[str, TagPolicyRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyRequest]:
        return self.inner.list()


def new_cached_tag_policy_request_store(
    inner: MemoryTagPolicyRequestStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyRequestStore:
    return CachedTagPolicyRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyRequestQuery:
    """Selects tag policy requests. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyRequest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyRequest]) -> list[TagPolicyRequest]:
        matched: list[TagPolicyRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_requests(store: TagPolicyRequestStore, query: TagPolicyRequestQuery) -> list[TagPolicyRequest]:
    return query.apply(store.list())


def tag_policy_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48165.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48165.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_tag_policy_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def tag_policy_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def tag_policy_request_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
