"""Manual join path requests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualJoinPathRequestStatus(StrEnum):
    """Where a manual join path request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualJoinPathRequest:
    """A manual join path request. Its code is unique within a tenant."""

    code: str
    title: str
    rate: float
    weight: float
    threshold: float
    visible: bool
    grace_days: int
    owner_id: str
    bytes_scanned: int
    source: str
    status: ManualJoinPathRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualJoinPathRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualJoinPathRequestStatus) -> bool:
        match self.status:
            case ManualJoinPathRequestStatus.OPEN:
                return next_ == ManualJoinPathRequestStatus.RESOLVED or next_ == ManualJoinPathRequestStatus.ARCHIVED
            case ManualJoinPathRequestStatus.IN_REVIEW:
                return next_ == ManualJoinPathRequestStatus.ARCHIVED
            case ManualJoinPathRequestStatus.RESOLVED:
                match next_:
                    case ManualJoinPathRequestStatus.REOPENED | ManualJoinPathRequestStatus.ARCHIVED:
                        return True
                return False
            case ManualJoinPathRequestStatus.REOPENED:
                return next_ == ManualJoinPathRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualJoinPathRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual join path request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual join path request'} {self.code}"

    def projected_load(self) -> float:
        return round(self.threshold + float(self.bytes_scanned), 2)

    def copy(self) -> ManualJoinPathRequest:
        return ManualJoinPathRequest(
            code=self.code,
            title=self.title,
            rate=self.rate,
            weight=self.weight,
            threshold=self.threshold,
            visible=self.visible,
            grace_days=self.grace_days,
            owner_id=self.owner_id,
            bytes_scanned=self.bytes_scanned,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_manual_join_path_request(code: str, title: str) -> ManualJoinPathRequest:
    """Starts a manual join path request in status open."""
    return ManualJoinPathRequest(
        code=code,
        title=title,
        rate=0.0,
        weight=0.0,
        threshold=0.0,
        visible=False,
        grace_days=0,
        owner_id="",
        bytes_scanned=0,
        source="",
        status=ManualJoinPathRequestStatus.OPEN,
    )


class ManualJoinPathRequestRule(Protocol):
    """A rule a manual join path request must pass. Check returns its problems, or none."""

    def check(self, item: ManualJoinPathRequest) -> list[str]: ...


@dataclass
class ManualJoinPathRequestRequiredCodeRule:
    message: str

    def check(self, item: ManualJoinPathRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualJoinPathRequestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ManualJoinPathRequest) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualJoinPathRequestVisibleGuardRule:
    limit: float

    def check(self, item: ManualJoinPathRequest) -> list[str]:
        if item.visible and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while visible"]
        return []


@dataclass
class ManualJoinPathRequestRequiredOwnerIdRule:
    message: str

    def check(self, item: ManualJoinPathRequest) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualJoinPathRequestValidator:
    """Runs every rule of a manual join path request."""

    rules: list[ManualJoinPathRequestRule]

    def validate(self, item: ManualJoinPathRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualJoinPathRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualJoinPathRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_join_path_request_validator() -> ManualJoinPathRequestValidator:
    return ManualJoinPathRequestValidator(
        rules=[ManualJoinPathRequestRequiredCodeRule(message="manual join path request needs this field"), ManualJoinPathRequestThresholdRangeRule(min=2.5, max=2943.4), ManualJoinPathRequestVisibleGuardRule(limit=6.9), ManualJoinPathRequestRequiredOwnerIdRule(message="manual join path request needs this field")],
    )


class ManualJoinPathRequestStore(Protocol):
    """Keeps manual join path requests by code."""

    def find(self, code: str) -> ManualJoinPathRequest | None: ...

    def save(self, item: ManualJoinPathRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualJoinPathRequest]: ...


@dataclass
class MemoryManualJoinPathRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualJoinPathRequest]
    order: list[str]

    def find(self, code: str) -> ManualJoinPathRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualJoinPathRequest) -> None:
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

    def list(self) -> list[ManualJoinPathRequest]:
        out: list[ManualJoinPathRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_join_path_request_store() -> ManualJoinPathRequestStore:
    return MemoryManualJoinPathRequestStore(items={}, order=[])


@dataclass
class CachedManualJoinPathRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualJoinPathRequestStore
    entries: dict[str, ManualJoinPathRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualJoinPathRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualJoinPathRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualJoinPathRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualJoinPathRequest]:
        return self.inner.list()


def new_cached_manual_join_path_request_store(
    inner: MemoryManualJoinPathRequestStore,
    ttl: int,
    clock: Clock,
) -> ManualJoinPathRequestStore:
    return CachedManualJoinPathRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualJoinPathRequestQuery:
    """Selects manual join path requests. Empty fields match all."""

    source: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualJoinPathRequest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualJoinPathRequest]) -> list[ManualJoinPathRequest]:
        matched: list[ManualJoinPathRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_join_path_requests(
    store: ManualJoinPathRequestStore,
    query: ManualJoinPathRequestQuery,
) -> list[ManualJoinPathRequest]:
    return query.apply(store.list())


@dataclass
class ManualJoinPathRequestView:
    """How screens and exports show a manual join path request."""

    code_text: str
    title: str
    rate: str
    weight_text: str
    threshold: str
    visible: str
    grace_days_text: str
    owner_id: str
    bytes_scanned_text: str
    source: str
    status_label: str


def to_manual_join_path_request_view(item: ManualJoinPathRequest) -> ManualJoinPathRequestView:
    return ManualJoinPathRequestView(
        code_text=item.code,
        title=truncate(item.title, 120),
        rate=format(item.rate, ".2f"),
        weight_text=format(item.weight, ".2f"),
        threshold=format(item.threshold, ".2f"),
        visible=f"{item.visible}",
        grace_days_text=str(item.grace_days),
        owner_id=truncate(item.owner_id, 120),
        bytes_scanned_text=str(item.bytes_scanned),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_manual_join_path_request_views(items: list[ManualJoinPathRequest]) -> list[ManualJoinPathRequestView]:
    views: list[ManualJoinPathRequestView] = []
    for item in items:
        views.append(to_manual_join_path_request_view(item))
    return views


def sum_manual_join_path_request_view(view: ManualJoinPathRequestView) -> float:
    parsed_rate = float(view.rate)
    parsed_weight = float(view.weight_text)
    parsed_threshold = float(view.threshold)
    return parsed_rate + parsed_weight + parsed_threshold


@dataclass
class ManualJoinPathRequestCoordinator:
    """Moves manual join path requests through their life cycle and keeps a journal of what it did."""

    store: ManualJoinPathRequestStore
    validator: ManualJoinPathRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual join path request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualJoinPathRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual join path request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualJoinPathRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_manual_join_path_request_coordinator(
    store: ManualJoinPathRequestStore,
    clock: Clock,
) -> ManualJoinPathRequestCoordinator:
    return ManualJoinPathRequestCoordinator(
        store=store,
        validator=default_manual_join_path_request_validator(),
        clock=clock,
        journal=[],
    )


def probe_manual_join_path_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-join-path-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_join_path_request_code(code: str) -> str:
    """Puts a manual join path request code in its canonical MJPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MJPR-"):
        return clean
    return f"MJPR-{clean.replace(' ', '-')}"
