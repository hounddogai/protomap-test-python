"""Manual schedule requests: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualScheduleRequestStatus(StrEnum):
    """Where a manual schedule request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualScheduleRequest:
    """A manual schedule request as the schedule team keeps it."""

    code: str
    label: str
    window_days: int
    feature_name: str
    version: int
    pinned: bool
    external_ref: str
    cost: float
    owner_team: str
    description: str
    status: ManualScheduleRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualScheduleRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualScheduleRequestStatus) -> bool:
        match self.status:
            case ManualScheduleRequestStatus.DRAFT:
                return next_ == ManualScheduleRequestStatus.CLOSED
            case ManualScheduleRequestStatus.PENDING:
                match next_:
                    case ManualScheduleRequestStatus.ACTIVE | ManualScheduleRequestStatus.CLOSED:
                        return True
                return False
            case ManualScheduleRequestStatus.ACTIVE:
                match next_:
                    case ManualScheduleRequestStatus.SUSPENDED:
                        return True
                return False
            case ManualScheduleRequestStatus.SUSPENDED:
                match next_:
                    case ManualScheduleRequestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualScheduleRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual schedule request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(float(self.version) * self.cost, 2)

    def copy(self) -> ManualScheduleRequest:
        return ManualScheduleRequest(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            feature_name=self.feature_name,
            version=self.version,
            pinned=self.pinned,
            external_ref=self.external_ref,
            cost=self.cost,
            owner_team=self.owner_team,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_schedule_request(code: str, label: str) -> ManualScheduleRequest:
    """Starts a manual schedule request in status draft."""
    return ManualScheduleRequest(
        code=code,
        label=label,
        window_days=0,
        feature_name="",
        version=0,
        pinned=False,
        external_ref="",
        cost=0.0,
        owner_team="",
        description="",
        status=ManualScheduleRequestStatus.DRAFT,
    )


class ManualScheduleRequestRule(Protocol):
    """A rule a manual schedule request must pass. Check returns its problems, or none."""

    def check(self, item: ManualScheduleRequest) -> list[str]: ...


@dataclass
class ManualScheduleRequestFeatureNameLengthRule:
    max_length: int

    def check(self, item: ManualScheduleRequest) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualScheduleRequestRequiredExternalRefRule:
    message: str

    def check(self, item: ManualScheduleRequest) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualScheduleRequestWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualScheduleRequest) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class ManualScheduleRequestLabelLengthRule:
    max_length: int

    def check(self, item: ManualScheduleRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualScheduleRequestVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualScheduleRequest) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualScheduleRequestValidator:
    """Runs every rule of a manual schedule request."""

    rules: list[ManualScheduleRequestRule]

    def validate(self, item: ManualScheduleRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualScheduleRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualScheduleRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_schedule_request_validator() -> ManualScheduleRequestValidator:
    return ManualScheduleRequestValidator(
        rules=[ManualScheduleRequestFeatureNameLengthRule(max_length=86400), ManualScheduleRequestRequiredExternalRefRule(message="manual schedule request needs this field"), ManualScheduleRequestWindowDaysRangeRule(min=120, max=3600), ManualScheduleRequestLabelLengthRule(max_length=80), ManualScheduleRequestVersionRangeRule(min=1000, max=3600)],
    )


class ManualScheduleRequestStore(Protocol):
    """Keeps manual schedule requests by code."""

    def find(self, code: str) -> ManualScheduleRequest | None: ...

    def save(self, item: ManualScheduleRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualScheduleRequest]: ...


@dataclass
class MemoryManualScheduleRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualScheduleRequest]
    order: list[str]

    def find(self, code: str) -> ManualScheduleRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualScheduleRequest) -> None:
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

    def list(self) -> list[ManualScheduleRequest]:
        out: list[ManualScheduleRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_schedule_request_store() -> ManualScheduleRequestStore:
    return MemoryManualScheduleRequestStore(items={}, order=[])


@dataclass
class CachedManualScheduleRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualScheduleRequestStore
    entries: dict[str, ManualScheduleRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualScheduleRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualScheduleRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualScheduleRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualScheduleRequest]:
        return self.inner.list()


def new_cached_manual_schedule_request_store(
    inner: MemoryManualScheduleRequestStore,
    ttl: int,
    clock: Clock,
) -> ManualScheduleRequestStore:
    return CachedManualScheduleRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualScheduleRequestQuery:
    """Selects manual schedule requests. Empty fields match all."""

    owner_team: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualScheduleRequest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualScheduleRequest]) -> list[ManualScheduleRequest]:
        matched: list[ManualScheduleRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_schedule_requests(
    store: ManualScheduleRequestStore,
    query: ManualScheduleRequestQuery,
) -> list[ManualScheduleRequest]:
    return query.apply(store.list())


@dataclass
class ManualScheduleRequestView:
    """How screens and exports show a manual schedule request."""

    code: str
    label: str
    window_days_text: str
    feature_name: str
    version: str
    pinned: str
    external_ref: str
    cost: str
    owner_team: str
    description_text: str
    status_label: str


def to_manual_schedule_request_view(item: ManualScheduleRequest) -> ManualScheduleRequestView:
    return ManualScheduleRequestView(
        code=item.code,
        label=truncate(item.label, 120),
        window_days_text=str(item.window_days),
        feature_name=truncate(item.feature_name, 80),
        version=str(item.version),
        pinned=f"{item.pinned}",
        external_ref=item.external_ref,
        cost=format(item.cost, ".2f"),
        owner_team=item.owner_team,
        description_text=truncate(item.description, 40),
        status_label=f"{item.status}".upper(),
    )


def to_manual_schedule_request_views(items: list[ManualScheduleRequest]) -> list[ManualScheduleRequestView]:
    views: list[ManualScheduleRequestView] = []
    for item in items:
        views.append(to_manual_schedule_request_view(item))
    return views


def sum_manual_schedule_request_view(view: ManualScheduleRequestView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_version = int(view.version)
    parsed_cost = float(view.cost)
    return float(parsed_window_days) + float(parsed_version) + parsed_cost


def probe_manual_schedule_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-schedule-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_schedule_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73385.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73385.0:
            break
        spent += amount
        accepted += 1
    return accepted
