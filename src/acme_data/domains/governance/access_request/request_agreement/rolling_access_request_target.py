"""Rolling access request targets: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RollingAccessRequestTargetStatus(StrEnum):
    """Where a rolling access request target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingAccessRequestTarget:
    """The record of a rolling access request target and its current status."""

    code: str
    name: str
    attempts: int
    approved: bool
    segment: str
    limit: int
    archived: bool
    active: bool
    status: RollingAccessRequestTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAccessRequestTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingAccessRequestTargetStatus) -> bool:
        match self.status:
            case RollingAccessRequestTargetStatus.REQUESTED:
                match next_:
                    case RollingAccessRequestTargetStatus.EXPIRED:
                        return True
                return False
            case RollingAccessRequestTargetStatus.GRANTED:
                match next_:
                    case RollingAccessRequestTargetStatus.REVOKED:
                        return True
                return False
            case RollingAccessRequestTargetStatus.REVOKED:
                return next_ == RollingAccessRequestTargetStatus.EXPIRED
        return False

    def move_to(self, next_: RollingAccessRequestTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling access request target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(float(self.attempts) * float(self.limit), 2)

    def copy(self) -> RollingAccessRequestTarget:
        return RollingAccessRequestTarget(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            approved=self.approved,
            segment=self.segment,
            limit=self.limit,
            archived=self.archived,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_access_request_target(code: str, name: str) -> RollingAccessRequestTarget:
    """Starts a rolling access request target in status requested."""
    return RollingAccessRequestTarget(
        code=code,
        name=name,
        attempts=0,
        approved=False,
        segment="",
        limit=0,
        archived=False,
        active=False,
        status=RollingAccessRequestTargetStatus.REQUESTED,
    )


class RollingAccessRequestTargetRule(Protocol):
    """A rule a rolling access request target must pass. Check returns its problems, or none."""

    def check(self, item: RollingAccessRequestTarget) -> list[str]: ...


@dataclass
class RollingAccessRequestTargetRequiredSegmentRule:
    message: str

    def check(self, item: RollingAccessRequestTarget) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAccessRequestTargetRequiredNameRule:
    message: str

    def check(self, item: RollingAccessRequestTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAccessRequestTargetCodePrefixRule:
    prefix: str

    def check(self, item: RollingAccessRequestTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingAccessRequestTargetValidator:
    """Runs every rule of a rolling access request target."""

    rules: list[RollingAccessRequestTargetRule]

    def validate(self, item: RollingAccessRequestTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingAccessRequestTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAccessRequestTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_access_request_target_validator() -> RollingAccessRequestTargetValidator:
    return RollingAccessRequestTargetValidator(
        rules=[RollingAccessRequestTargetRequiredSegmentRule(message="rolling access request target needs an entry"), RollingAccessRequestTargetRequiredNameRule(message="rolling access request target needs a value"), RollingAccessRequestTargetCodePrefixRule(prefix="X")],
    )


class RollingAccessRequestTargetStore(Protocol):
    """Keeps rolling access request targets by code."""

    def find(self, code: str) -> RollingAccessRequestTarget | None: ...

    def save(self, item: RollingAccessRequestTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAccessRequestTarget]: ...


@dataclass
class MemoryRollingAccessRequestTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAccessRequestTarget]
    order: list[str]

    def find(self, code: str) -> RollingAccessRequestTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAccessRequestTarget) -> None:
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

    def list(self) -> list[RollingAccessRequestTarget]:
        out: list[RollingAccessRequestTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_access_request_target_store() -> RollingAccessRequestTargetStore:
    return MemoryRollingAccessRequestTargetStore(items={}, order=[])


@dataclass
class CachedRollingAccessRequestTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAccessRequestTargetStore
    entries: dict[str, RollingAccessRequestTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAccessRequestTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAccessRequestTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAccessRequestTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAccessRequestTarget]:
        return self.inner.list()


def new_cached_rolling_access_request_target_store(
    inner: MemoryRollingAccessRequestTargetStore,
    ttl: int,
    clock: Clock,
) -> RollingAccessRequestTargetStore:
    return CachedRollingAccessRequestTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAccessRequestTargetQuery:
    """Selects rolling access request targets. Empty fields match all."""

    segment: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAccessRequestTarget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAccessRequestTarget]) -> list[RollingAccessRequestTarget]:
        matched: list[RollingAccessRequestTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_access_request_targets(
    store: RollingAccessRequestTargetStore,
    query: RollingAccessRequestTargetQuery,
) -> list[RollingAccessRequestTarget]:
    return query.apply(store.list())


@dataclass
class RollingAccessRequestTargetView:
    """How screens and exports show a rolling access request target."""

    code: str
    name: str
    attempts: str
    approved: str
    segment: str
    limit: str
    archived: str
    active: str
    status_label: str


def to_rolling_access_request_target_view(item: RollingAccessRequestTarget) -> RollingAccessRequestTargetView:
    return RollingAccessRequestTargetView(
        code=item.code,
        name=item.name,
        attempts=str(item.attempts),
        approved=f"{item.approved}",
        segment=item.segment,
        limit=str(item.limit),
        archived=f"{item.archived}",
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_access_request_target_views(
    items: list[RollingAccessRequestTarget],
) -> list[RollingAccessRequestTargetView]:
    views: list[RollingAccessRequestTargetView] = []
    for item in items:
        views.append(to_rolling_access_request_target_view(item))
    return views


def sum_rolling_access_request_target_view(view: RollingAccessRequestTargetView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_limit = int(view.limit)
    return float(parsed_attempts) + float(parsed_limit)


def classify_rolling_access_request_target(score: float) -> str:
    """Names the band a rolling access request target score falls in."""
    if score < 19.5:
        return "minimal"
    if score < 58.6:
        return "low"
    if score < 65.6:
        return "high"
    if score < 80.8:
        return "watch"
    return "medium"


def rolling_access_request_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_access_request_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def rolling_access_request_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
