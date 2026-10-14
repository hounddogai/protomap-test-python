"""Manual query plan preferences: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualQueryPlanPreferenceStatus(StrEnum):
    """Where a manual query plan preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualQueryPlanPreference:
    """The record of a manual query plan preference and its current status."""

    code: str
    title: str
    quantity: int
    tags: list[str]
    ceiling: float
    approved: bool
    row_count: int
    starts_at: int
    cost: float
    status: ManualQueryPlanPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQueryPlanPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualQueryPlanPreferenceStatus) -> bool:
        match self.status:
            case ManualQueryPlanPreferenceStatus.OPEN:
                return next_ == ManualQueryPlanPreferenceStatus.IN_REVIEW or next_ == ManualQueryPlanPreferenceStatus.RESOLVED
            case ManualQueryPlanPreferenceStatus.IN_REVIEW:
                return next_ == ManualQueryPlanPreferenceStatus.RESOLVED or next_ == ManualQueryPlanPreferenceStatus.REOPENED
            case ManualQueryPlanPreferenceStatus.RESOLVED:
                match next_:
                    case ManualQueryPlanPreferenceStatus.REOPENED:
                        return True
                return False
            case ManualQueryPlanPreferenceStatus.REOPENED:
                return next_ == ManualQueryPlanPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualQueryPlanPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual query plan preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'manual query plan preference'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(self.cost - self.ceiling, 2)

    def copy(self) -> ManualQueryPlanPreference:
        return ManualQueryPlanPreference(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            tags=self.tags,
            ceiling=self.ceiling,
            approved=self.approved,
            row_count=self.row_count,
            starts_at=self.starts_at,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_query_plan_preference(code: str, title: str) -> ManualQueryPlanPreference:
    """Starts a manual query plan preference in status open."""
    return ManualQueryPlanPreference(
        code=code,
        title=title,
        quantity=0,
        tags=[],
        ceiling=0.0,
        approved=False,
        row_count=0,
        starts_at=0,
        cost=0.0,
        status=ManualQueryPlanPreferenceStatus.OPEN,
    )


class ManualQueryPlanPreferenceRule(Protocol):
    """A rule a manual query plan preference must pass. Check returns its problems, or none."""

    def check(self, item: ManualQueryPlanPreference) -> list[str]: ...


@dataclass
class ManualQueryPlanPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: ManualQueryPlanPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualQueryPlanPreferenceApprovedGuardRule:
    limit: int

    def check(self, item: ManualQueryPlanPreference) -> list[str]:
        if item.approved and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while approved"]
        return []


@dataclass
class ManualQueryPlanPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: ManualQueryPlanPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQueryPlanPreferenceValidator:
    """Runs every rule of a manual query plan preference."""

    rules: list[ManualQueryPlanPreferenceRule]

    def validate(self, item: ManualQueryPlanPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualQueryPlanPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQueryPlanPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_query_plan_preference_validator() -> ManualQueryPlanPreferenceValidator:
    return ManualQueryPlanPreferenceValidator(
        rules=[ManualQueryPlanPreferenceCodePrefixRule(prefix="X"), ManualQueryPlanPreferenceApprovedGuardRule(limit=1000), ManualQueryPlanPreferenceTitleLengthRule(max_length=64)],
    )


class ManualQueryPlanPreferenceStore(Protocol):
    """Keeps manual query plan preferences by code."""

    def find(self, code: str) -> ManualQueryPlanPreference | None: ...

    def save(self, item: ManualQueryPlanPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQueryPlanPreference]: ...


@dataclass
class MemoryManualQueryPlanPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQueryPlanPreference]
    order: list[str]

    def find(self, code: str) -> ManualQueryPlanPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQueryPlanPreference) -> None:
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

    def list(self) -> list[ManualQueryPlanPreference]:
        out: list[ManualQueryPlanPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_query_plan_preference_store() -> ManualQueryPlanPreferenceStore:
    return MemoryManualQueryPlanPreferenceStore(items={}, order=[])


@dataclass
class CachedManualQueryPlanPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQueryPlanPreferenceStore
    entries: dict[str, ManualQueryPlanPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQueryPlanPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQueryPlanPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQueryPlanPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQueryPlanPreference]:
        return self.inner.list()


def new_cached_manual_query_plan_preference_store(
    inner: MemoryManualQueryPlanPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ManualQueryPlanPreferenceStore:
    return CachedManualQueryPlanPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQueryPlanPreferenceQuery:
    """Selects manual query plan preferences. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQueryPlanPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQueryPlanPreference]) -> list[ManualQueryPlanPreference]:
        matched: list[ManualQueryPlanPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_query_plan_preferences(
    store: ManualQueryPlanPreferenceStore,
    query: ManualQueryPlanPreferenceQuery,
) -> list[ManualQueryPlanPreference]:
    return query.apply(store.list())


@dataclass
class ManualQueryPlanPreferenceView:
    """How screens and exports show a manual query plan preference."""

    code: str
    title: str
    quantity: str
    ceiling_text: str
    approved: str
    row_count_text: str
    starts_at: str
    cost: str
    status_label: str


def to_manual_query_plan_preference_view(item: ManualQueryPlanPreference) -> ManualQueryPlanPreferenceView:
    return ManualQueryPlanPreferenceView(
        code=truncate(item.code, 80),
        title=truncate(item.title, 64),
        quantity=str(item.quantity),
        ceiling_text=format(item.ceiling, ".2f"),
        approved=f"{item.approved}",
        row_count_text=str(item.row_count),
        starts_at=str(item.starts_at),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_query_plan_preference_views(
    items: list[ManualQueryPlanPreference],
) -> list[ManualQueryPlanPreferenceView]:
    views: list[ManualQueryPlanPreferenceView] = []
    for item in items:
        views.append(to_manual_query_plan_preference_view(item))
    return views


def sum_manual_query_plan_preference_view(view: ManualQueryPlanPreferenceView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_ceiling = float(view.ceiling_text)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_quantity) + parsed_ceiling + float(parsed_row_count)


@dataclass
class ManualQueryPlanPreferenceCoordinator:
    """Moves manual query plan preferences through their life cycle and keeps a journal of what it did."""

    store: ManualQueryPlanPreferenceStore
    validator: ManualQueryPlanPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query plan preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualQueryPlanPreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query plan preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualQueryPlanPreferenceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_manual_query_plan_preference_coordinator(
    store: ManualQueryPlanPreferenceStore,
    clock: Clock,
) -> ManualQueryPlanPreferenceCoordinator:
    return ManualQueryPlanPreferenceCoordinator(
        store=store,
        validator=default_manual_query_plan_preference_validator(),
        clock=clock,
        journal=[],
    )


def probe_manual_query_plan_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-query-plan-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_query_plan_preference_code(code: str) -> str:
    """Puts a manual query plan preference code in its canonical MQPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MQPP-"):
        return clean
    return f"MQPP-{clean.replace(' ', '-')}"
