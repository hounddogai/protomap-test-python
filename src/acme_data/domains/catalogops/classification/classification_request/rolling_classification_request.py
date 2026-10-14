"""Rolling classification requests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class RollingClassificationRequestStatus(StrEnum):
    """Where a rolling classification request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingClassificationRequest:
    """One rolling classification request, with what the planners need to act on it."""

    code: str
    title: str
    priority: int
    sample_rate: float
    visible: bool
    summary: str
    category: str
    status: RollingClassificationRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingClassificationRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingClassificationRequestStatus) -> bool:
        match self.status:
            case RollingClassificationRequestStatus.IDLE:
                return next_ == RollingClassificationRequestStatus.DRAINING
            case RollingClassificationRequestStatus.WARMING:
                match next_:
                    case RollingClassificationRequestStatus.READY | RollingClassificationRequestStatus.STOPPED:
                        return True
                return False
            case RollingClassificationRequestStatus.READY:
                return next_ == RollingClassificationRequestStatus.DRAINING or next_ == RollingClassificationRequestStatus.STOPPED
            case RollingClassificationRequestStatus.DRAINING:
                return next_ == RollingClassificationRequestStatus.STOPPED
        return False

    def move_to(self, next_: RollingClassificationRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling classification request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling classification request'} {self.code}"

    def effective_value(self) -> float:
        return round(self.sample_rate + float(self.priority), 2)

    def copy(self) -> RollingClassificationRequest:
        return RollingClassificationRequest(
            code=self.code,
            title=self.title,
            priority=self.priority,
            sample_rate=self.sample_rate,
            visible=self.visible,
            summary=self.summary,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_classification_request(code: str, title: str) -> RollingClassificationRequest:
    """Starts a rolling classification request in status idle."""
    return RollingClassificationRequest(
        code=code,
        title=title,
        priority=0,
        sample_rate=0.0,
        visible=False,
        summary="",
        category="",
        status=RollingClassificationRequestStatus.IDLE,
    )


class RollingClassificationRequestRule(Protocol):
    """A rule a rolling classification request must pass. Check returns its problems, or none."""

    def check(self, item: RollingClassificationRequest) -> list[str]: ...


@dataclass
class RollingClassificationRequestCodeLengthRule:
    max_length: int

    def check(self, item: RollingClassificationRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationRequestRequiredCodeRule:
    message: str

    def check(self, item: RollingClassificationRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingClassificationRequestVisibleGuardRule:
    limit: int

    def check(self, item: RollingClassificationRequest) -> list[str]:
        if item.visible and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while visible"]
        return []


@dataclass
class RollingClassificationRequestAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: RollingClassificationRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is expired"]
        return []


@dataclass
class RollingClassificationRequestCategoryLengthRule:
    max_length: int

    def check(self, item: RollingClassificationRequest) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationRequestSummaryLengthRule:
    max_length: int

    def check(self, item: RollingClassificationRequest) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationRequestValidator:
    """Runs every rule of a rolling classification request."""

    rules: list[RollingClassificationRequestRule]

    def validate(self, item: RollingClassificationRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingClassificationRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingClassificationRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_classification_request_validator() -> RollingClassificationRequestValidator:
    return RollingClassificationRequestValidator(
        rules=[RollingClassificationRequestCodeLengthRule(max_length=64), RollingClassificationRequestRequiredCodeRule(message="rolling classification request needs an entry"), RollingClassificationRequestVisibleGuardRule(limit=32), RollingClassificationRequestAllowedSummaryRule(allowed=[]), RollingClassificationRequestCategoryLengthRule(max_length=255), RollingClassificationRequestSummaryLengthRule(max_length=120)],
    )


class RollingClassificationRequestStore(Protocol):
    """Keeps rolling classification requests by code."""

    def find(self, code: str) -> RollingClassificationRequest | None: ...

    def save(self, item: RollingClassificationRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingClassificationRequest]: ...


@dataclass
class MemoryRollingClassificationRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingClassificationRequest]
    order: list[str]

    def find(self, code: str) -> RollingClassificationRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingClassificationRequest) -> None:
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

    def list(self) -> list[RollingClassificationRequest]:
        out: list[RollingClassificationRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_classification_request_store() -> RollingClassificationRequestStore:
    return MemoryRollingClassificationRequestStore(items={}, order=[])


@dataclass
class CachedRollingClassificationRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingClassificationRequestStore
    entries: dict[str, RollingClassificationRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingClassificationRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingClassificationRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingClassificationRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingClassificationRequest]:
        return self.inner.list()


def new_cached_rolling_classification_request_store(
    inner: MemoryRollingClassificationRequestStore,
    ttl: int,
    clock: Clock,
) -> RollingClassificationRequestStore:
    return CachedRollingClassificationRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingClassificationRequestQuery:
    """Selects rolling classification requests. Empty fields match all."""

    category: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingClassificationRequest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingClassificationRequest]) -> list[RollingClassificationRequest]:
        matched: list[RollingClassificationRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_classification_requests(
    store: RollingClassificationRequestStore,
    query: RollingClassificationRequestQuery,
) -> list[RollingClassificationRequest]:
    return query.apply(store.list())


@dataclass
class RollingClassificationRequestView:
    """How screens and exports show a rolling classification request."""

    code: str
    title: str
    priority_text: str
    sample_rate: str
    visible: str
    summary: str
    category_text: str
    status_label: str


def to_rolling_classification_request_view(item: RollingClassificationRequest) -> RollingClassificationRequestView:
    return RollingClassificationRequestView(
        code=truncate(item.code, 40),
        title=truncate(item.title, 40),
        priority_text=str(item.priority),
        sample_rate=format(item.sample_rate, ".2f"),
        visible=f"{item.visible}",
        summary=truncate(item.summary, 80),
        category_text=truncate(item.category, 120),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_classification_request_views(
    items: list[RollingClassificationRequest],
) -> list[RollingClassificationRequestView]:
    views: list[RollingClassificationRequestView] = []
    for item in items:
        views.append(to_rolling_classification_request_view(item))
    return views


def sum_rolling_classification_request_view(view: RollingClassificationRequestView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_priority) + parsed_sample_rate


@dataclass
class RollingClassificationRequestManager:
    """Moves rolling classification requests through their life cycle and keeps a journal of what it did."""

    store: RollingClassificationRequestStore
    validator: RollingClassificationRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling classification request {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingClassificationRequestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling classification request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingClassificationRequestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_rolling_classification_request_manager(
    store: RollingClassificationRequestStore,
    clock: Clock,
) -> RollingClassificationRequestManager:
    return RollingClassificationRequestManager(
        store=store,
        validator=default_rolling_classification_request_validator(),
        clock=clock,
        journal=[],
    )


def normalize_rolling_classification_request_code(code: str) -> str:
    """Puts a rolling classification request code in its canonical RCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCR-"):
        return clean
    return f"RCR-{clean.replace(' ', '-')}"


def merge_rolling_classification_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
