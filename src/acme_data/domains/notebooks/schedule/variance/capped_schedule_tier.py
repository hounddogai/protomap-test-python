"""Capped schedule tiers: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.assignment.primary_notebook_exception import (
    PrimaryNotebookException,
    classify_primary_notebook_exception,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class CappedScheduleTierStatus(StrEnum):
    """Where a capped schedule tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedScheduleTier:
    """A capped schedule tier. Its code is unique within a tenant."""

    code: str
    title: str
    minimum: float
    model_id: str
    external_ref: str
    status: CappedScheduleTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedScheduleTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedScheduleTierStatus) -> bool:
        match self.status:
            case CappedScheduleTierStatus.DRAFT:
                return next_ == CappedScheduleTierStatus.PENDING
            case CappedScheduleTierStatus.PENDING:
                return next_ == CappedScheduleTierStatus.ACTIVE or next_ == CappedScheduleTierStatus.CLOSED
            case CappedScheduleTierStatus.ACTIVE:
                return next_ == CappedScheduleTierStatus.SUSPENDED or next_ == CappedScheduleTierStatus.CLOSED
            case CappedScheduleTierStatus.SUSPENDED:
                return next_ == CappedScheduleTierStatus.CLOSED
        return False

    def move_to(self, next_: CappedScheduleTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped schedule tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> CappedScheduleTier:
        return CappedScheduleTier(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            model_id=self.model_id,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_schedule_tier(code: str, title: str) -> CappedScheduleTier:
    """Starts a capped schedule tier in status draft."""
    return CappedScheduleTier(
        code=code,
        title=title,
        minimum=0.0,
        model_id="",
        external_ref="",
        status=CappedScheduleTierStatus.DRAFT,
    )


class CappedScheduleTierRule(Protocol):
    """A rule a capped schedule tier must pass. Check returns its problems, or none."""

    def check(self, item: CappedScheduleTier) -> list[str]: ...


@dataclass
class CappedScheduleTierRequiredModelIdRule:
    message: str

    def check(self, item: CappedScheduleTier) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedScheduleTierRequiredCodeRule:
    message: str

    def check(self, item: CappedScheduleTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedScheduleTierCodePrefixRule:
    prefix: str

    def check(self, item: CappedScheduleTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedScheduleTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedScheduleTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class CappedScheduleTierModelIdLengthRule:
    max_length: int

    def check(self, item: CappedScheduleTier) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedScheduleTierValidator:
    """Runs every rule of a capped schedule tier."""

    rules: list[CappedScheduleTierRule]

    def validate(self, item: CappedScheduleTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedScheduleTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedScheduleTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_schedule_tier_validator() -> CappedScheduleTierValidator:
    return CappedScheduleTierValidator(
        rules=[CappedScheduleTierRequiredModelIdRule(message="capped schedule tier needs an entry"), CappedScheduleTierRequiredCodeRule(message="capped schedule tier needs this field"), CappedScheduleTierCodePrefixRule(prefix="REF"), CappedScheduleTierAllowedCodeRule(allowed=[]), CappedScheduleTierModelIdLengthRule(max_length=86400)],
    )


class CappedScheduleTierStore(Protocol):
    """Keeps capped schedule tiers by code."""

    def find(self, code: str) -> CappedScheduleTier | None: ...

    def save(self, item: CappedScheduleTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedScheduleTier]: ...


@dataclass
class MemoryCappedScheduleTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedScheduleTier]
    order: list[str]

    def find(self, code: str) -> CappedScheduleTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedScheduleTier) -> None:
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

    def list(self) -> list[CappedScheduleTier]:
        out: list[CappedScheduleTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_schedule_tier_store() -> CappedScheduleTierStore:
    return MemoryCappedScheduleTierStore(items={}, order=[])


@dataclass
class CachedCappedScheduleTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedScheduleTierStore
    entries: dict[str, CappedScheduleTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedScheduleTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedScheduleTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedScheduleTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedScheduleTier]:
        return self.inner.list()


def new_cached_capped_schedule_tier_store(
    inner: MemoryCappedScheduleTierStore,
    ttl: int,
    clock: Clock,
) -> CappedScheduleTierStore:
    return CachedCappedScheduleTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedScheduleTierQuery:
    """Selects capped schedule tiers. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedScheduleTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedScheduleTier]) -> list[CappedScheduleTier]:
        matched: list[CappedScheduleTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_schedule_tiers(
    store: CappedScheduleTierStore,
    query: CappedScheduleTierQuery,
) -> list[CappedScheduleTier]:
    return query.apply(store.list())


@dataclass
class CappedScheduleTierView:
    """How screens and exports show a capped schedule tier."""

    code: str
    title: str
    minimum: str
    model_id: str
    external_ref: str
    status_label: str


def to_capped_schedule_tier_view(item: CappedScheduleTier) -> CappedScheduleTierView:
    return CappedScheduleTierView(
        code=truncate(item.code, 40),
        title=item.title,
        minimum=format(item.minimum, ".2f"),
        model_id=item.model_id,
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_capped_schedule_tier_views(items: list[CappedScheduleTier]) -> list[CappedScheduleTierView]:
    views: list[CappedScheduleTierView] = []
    for item in items:
        views.append(to_capped_schedule_tier_view(item))
    return views


def sum_capped_schedule_tier_view(view: CappedScheduleTierView) -> float:
    parsed_minimum = float(view.minimum)
    return parsed_minimum


@dataclass
class CappedScheduleTierManager:
    """Moves capped schedule tiers through their life cycle and keeps a journal of what it did."""

    store: CappedScheduleTierStore
    validator: CappedScheduleTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schedule tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedScheduleTierStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schedule tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedScheduleTierStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_capped_schedule_tier_manager(store: CappedScheduleTierStore, clock: Clock) -> CappedScheduleTierManager:
    return CappedScheduleTierManager(
        store=store,
        validator=default_capped_schedule_tier_validator(),
        clock=clock,
        journal=[],
    )


def normalize_capped_schedule_tier_code(code: str) -> str:
    """Puts a capped schedule tier code in its canonical CST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CST-"):
        return clean
    return f"CST-{clean.replace(' ', '-')}"


def classify_capped_schedule_tier(score: float) -> str:
    """Names the band a capped schedule tier score falls in."""
    if score < 19.2:
        return "elevated"
    if score < 36.2:
        return "minimal"
    if score < 74.6:
        return "high"
    return "low"


def summarize_primary_notebook_exceptions_for_tier(items: list[PrimaryNotebookException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_schedule_tiers_from_exception(items: list[PrimaryNotebookException]) -> list[CappedScheduleTier]:
    out: list[CappedScheduleTier] = []
    for item in items:
        derived = new_capped_schedule_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_capped_schedule_tier(item: CappedScheduleTier) -> str:
    return classify_primary_notebook_exception(item.measured_value())
