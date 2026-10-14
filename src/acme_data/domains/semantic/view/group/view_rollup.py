"""View rollups: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class ViewRollupStatus(StrEnum):
    """Where a view rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ViewRollup:
    """One view rollup, with what the planners need to act on it."""

    code: str
    name: str
    minimum: float
    external_ref: str
    discount: float
    freshness_hours: int
    status: ViewRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ViewRollupStatus) -> bool:
        match self.status:
            case ViewRollupStatus.IDLE:
                return next_ == ViewRollupStatus.DRAINING or next_ == ViewRollupStatus.STOPPED
            case ViewRollupStatus.WARMING:
                match next_:
                    case ViewRollupStatus.STOPPED:
                        return True
                return False
            case ViewRollupStatus.READY:
                match next_:
                    case ViewRollupStatus.DRAINING | ViewRollupStatus.STOPPED:
                        return True
                return False
            case ViewRollupStatus.DRAINING:
                match next_:
                    case ViewRollupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_load(self) -> float:
        return round(self.discount * float(self.freshness_hours), 2)

    def copy(self) -> ViewRollup:
        return ViewRollup(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            external_ref=self.external_ref,
            discount=self.discount,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_view_rollup(code: str, name: str) -> ViewRollup:
    """Starts a view rollup in status idle."""
    return ViewRollup(
        code=code,
        name=name,
        minimum=0.0,
        external_ref="",
        discount=0.0,
        freshness_hours=0,
        status=ViewRollupStatus.IDLE,
    )


class ViewRollupRule(Protocol):
    """A rule a view rollup must pass. Check returns its problems, or none."""

    def check(self, item: ViewRollup) -> list[str]: ...


@dataclass
class ViewRollupRequiredCodeRule:
    message: str

    def check(self, item: ViewRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewRollupCodePrefixRule:
    prefix: str

    def check(self, item: ViewRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewRollupRequiredExternalRefRule:
    message: str

    def check(self, item: ViewRollup) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewRollupNameLengthRule:
    max_length: int

    def check(self, item: ViewRollup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewRollupAllowedNameRule:
    allowed: list[str]

    def check(self, item: ViewRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class ViewRollupCodeLengthRule:
    max_length: int

    def check(self, item: ViewRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewRollupValidator:
    """Runs every rule of a view rollup."""

    rules: list[ViewRollupRule]

    def validate(self, item: ViewRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_rollup_validator() -> ViewRollupValidator:
    return ViewRollupValidator(
        rules=[ViewRollupRequiredCodeRule(message="view rollup needs an entry"), ViewRollupCodePrefixRule(prefix="X"), ViewRollupRequiredExternalRefRule(message="view rollup needs an entry"), ViewRollupNameLengthRule(max_length=86400), ViewRollupAllowedNameRule(allowed=["lenient", "global"]), ViewRollupCodeLengthRule(max_length=86400)],
    )


class ViewRollupStore(Protocol):
    """Keeps view rollups by code."""

    def find(self, code: str) -> ViewRollup | None: ...

    def save(self, item: ViewRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewRollup]: ...


@dataclass
class MemoryViewRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewRollup]
    order: list[str]

    def find(self, code: str) -> ViewRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewRollup) -> None:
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

    def list(self) -> list[ViewRollup]:
        out: list[ViewRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_rollup_store() -> ViewRollupStore:
    return MemoryViewRollupStore(items={}, order=[])


@dataclass
class CachedViewRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewRollupStore
    entries: dict[str, ViewRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewRollup]:
        return self.inner.list()


def new_cached_view_rollup_store(inner: MemoryViewRollupStore, ttl: int, clock: Clock) -> ViewRollupStore:
    return CachedViewRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewRollupQuery:
    """Selects view rollups. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewRollup]) -> list[ViewRollup]:
        matched: list[ViewRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_rollups(store: ViewRollupStore, query: ViewRollupQuery) -> list[ViewRollup]:
    return query.apply(store.list())


@dataclass
class ViewRollupView:
    """How screens and exports show a view rollup."""

    code_text: str
    name_text: str
    minimum: str
    external_ref_text: str
    discount_text: str
    freshness_hours_text: str
    status_label: str


def to_view_rollup_view(item: ViewRollup) -> ViewRollupView:
    return ViewRollupView(
        code_text=item.code,
        name_text=truncate(item.name, 40),
        minimum=format(item.minimum, ".2f"),
        external_ref_text=item.external_ref,
        discount_text=format(item.discount, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_view_rollup_views(items: list[ViewRollup]) -> list[ViewRollupView]:
    views: list[ViewRollupView] = []
    for item in items:
        views.append(to_view_rollup_view(item))
    return views


def sum_view_rollup_view(view: ViewRollupView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_discount = float(view.discount_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_minimum + parsed_discount + float(parsed_freshness_hours)


@dataclass
class ViewRollupManager:
    """Moves view rollups through their life cycle and keeps a journal of what it did."""

    store: ViewRollupStore
    validator: ViewRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewRollupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewRollupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_view_rollup_manager(store: ViewRollupStore, clock: Clock) -> ViewRollupManager:
    return ViewRollupManager(store=store, validator=default_view_rollup_validator(), clock=clock, journal=[])


def classify_view_rollup(score: float) -> str:
    """Names the band a view rollup score falls in."""
    if score < 3.7:
        return "elevated"
    if score < 79.0:
        return "watch"
    if score < 80.8:
        return "medium"
    if score < 83.7:
        return "high"
    return "critical"


def view_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
