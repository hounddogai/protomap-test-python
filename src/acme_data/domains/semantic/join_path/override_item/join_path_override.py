"""Join path overrides: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class JoinPathOverrideStatus(StrEnum):
    """Where a join path override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class JoinPathOverride:
    """One join path override, with what the planners need to act on it."""

    code: str
    label: str
    feature_name: str
    external_ref: str
    freshness_hours: int
    attempts: int
    starts_at: int
    status: JoinPathOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: JoinPathOverrideStatus) -> bool:
        match self.status:
            case JoinPathOverrideStatus.PLANNED:
                return next_ == JoinPathOverrideStatus.CANCELLED
            case JoinPathOverrideStatus.SCHEDULED:
                match next_:
                    case JoinPathOverrideStatus.IN_PROGRESS:
                        return True
                return False
            case JoinPathOverrideStatus.IN_PROGRESS:
                match next_:
                    case JoinPathOverrideStatus.CANCELLED:
                        return True
                return False
            case JoinPathOverrideStatus.COMPLETED:
                match next_:
                    case JoinPathOverrideStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'join path override'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.attempts) - float(self.freshness_hours), 2)

    def copy(self) -> JoinPathOverride:
        return JoinPathOverride(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            external_ref=self.external_ref,
            freshness_hours=self.freshness_hours,
            attempts=self.attempts,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_join_path_override(code: str, label: str) -> JoinPathOverride:
    """Starts a join path override in status planned."""
    return JoinPathOverride(
        code=code,
        label=label,
        feature_name="",
        external_ref="",
        freshness_hours=0,
        attempts=0,
        starts_at=0,
        status=JoinPathOverrideStatus.PLANNED,
    )


class JoinPathOverrideRule(Protocol):
    """A rule a join path override must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathOverride) -> list[str]: ...


@dataclass
class JoinPathOverrideExternalRefLengthRule:
    max_length: int

    def check(self, item: JoinPathOverride) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathOverrideCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathOverrideRequiredExternalRefRule:
    message: str

    def check(self, item: JoinPathOverride) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathOverrideAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: JoinPathOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is expired"]
        return []


@dataclass
class JoinPathOverrideLabelLengthRule:
    max_length: int

    def check(self, item: JoinPathOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathOverrideValidator:
    """Runs every rule of a join path override."""

    rules: list[JoinPathOverrideRule]

    def validate(self, item: JoinPathOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_override_validator() -> JoinPathOverrideValidator:
    return JoinPathOverrideValidator(
        rules=[JoinPathOverrideExternalRefLengthRule(max_length=86400), JoinPathOverrideCodeLengthRule(max_length=3600), JoinPathOverrideRequiredExternalRefRule(message="join path override needs a value"), JoinPathOverrideAllowedExternalRefRule(allowed=[]), JoinPathOverrideLabelLengthRule(max_length=32)],
    )


class JoinPathOverrideStore(Protocol):
    """Keeps join path overrides by code."""

    def find(self, code: str) -> JoinPathOverride | None: ...

    def save(self, item: JoinPathOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathOverride]: ...


@dataclass
class MemoryJoinPathOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathOverride]
    order: list[str]

    def find(self, code: str) -> JoinPathOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathOverride) -> None:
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

    def list(self) -> list[JoinPathOverride]:
        out: list[JoinPathOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_override_store() -> JoinPathOverrideStore:
    return MemoryJoinPathOverrideStore(items={}, order=[])


@dataclass
class CachedJoinPathOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathOverrideStore
    entries: dict[str, JoinPathOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathOverride]:
        return self.inner.list()


def new_cached_join_path_override_store(
    inner: MemoryJoinPathOverrideStore,
    ttl: int,
    clock: Clock,
) -> JoinPathOverrideStore:
    return CachedJoinPathOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathOverrideQuery:
    """Selects join path overrides. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathOverride]) -> list[JoinPathOverride]:
        matched: list[JoinPathOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_overrides(store: JoinPathOverrideStore, query: JoinPathOverrideQuery) -> list[JoinPathOverride]:
    return query.apply(store.list())


@dataclass
class JoinPathOverrideView:
    """How screens and exports show a join path override."""

    code_text: str
    label: str
    feature_name: str
    external_ref_text: str
    freshness_hours_text: str
    attempts: str
    starts_at: str
    status_label: str


def to_join_path_override_view(item: JoinPathOverride) -> JoinPathOverrideView:
    return JoinPathOverrideView(
        code_text=item.code,
        label=item.label,
        feature_name=item.feature_name,
        external_ref_text=truncate(item.external_ref, 80),
        freshness_hours_text=str(item.freshness_hours),
        attempts=str(item.attempts),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_override_views(items: list[JoinPathOverride]) -> list[JoinPathOverrideView]:
    views: list[JoinPathOverrideView] = []
    for item in items:
        views.append(to_join_path_override_view(item))
    return views


def sum_join_path_override_view(view: JoinPathOverrideView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_attempts = int(view.attempts)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_freshness_hours) + float(parsed_attempts) + float(parsed_starts_at)


@dataclass
class JoinPathOverrideService:
    """Moves join path overrides through their life cycle and keeps a journal of what it did."""

    store: JoinPathOverrideStore
    validator: JoinPathOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path override {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathOverrideStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathOverrideStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_join_path_override_service(store: JoinPathOverrideStore, clock: Clock) -> JoinPathOverrideService:
    return JoinPathOverrideService(
        store=store,
        validator=default_join_path_override_validator(),
        clock=clock,
        journal=[],
    )


def join_path_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_join_path_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_join_path_override_code(code: str) -> str:
    """Puts a join path override code in its canonical JPO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPO-"):
        return clean
    return f"JPO-{clean.replace(' ', '-')}"


def join_path_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
