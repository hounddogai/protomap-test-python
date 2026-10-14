"""Pending domain windows: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingDomainWindowStatus(StrEnum):
    """Where a pending domain window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingDomainWindow:
    """A pending domain window. Its code is unique within a tenant."""

    code: str
    title: str
    discount: float
    tags: list[str]
    grace_days: int
    watermark: int
    status: PendingDomainWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDomainWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingDomainWindowStatus) -> bool:
        match self.status:
            case PendingDomainWindowStatus.CREATED:
                match next_:
                    case PendingDomainWindowStatus.VALIDATED | PendingDomainWindowStatus.PUBLISHED:
                        return True
                return False
            case PendingDomainWindowStatus.VALIDATED:
                match next_:
                    case PendingDomainWindowStatus.PUBLISHED | PendingDomainWindowStatus.RETIRED:
                        return True
                return False
            case PendingDomainWindowStatus.PUBLISHED:
                match next_:
                    case PendingDomainWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingDomainWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending domain window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending domain window'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(self.discount + float(self.grace_days), 2)

    def copy(self) -> PendingDomainWindow:
        return PendingDomainWindow(
            code=self.code,
            title=self.title,
            discount=self.discount,
            tags=self.tags,
            grace_days=self.grace_days,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_domain_window(code: str, title: str) -> PendingDomainWindow:
    """Starts a pending domain window in status created."""
    return PendingDomainWindow(
        code=code,
        title=title,
        discount=0.0,
        tags=[],
        grace_days=0,
        watermark=0,
        status=PendingDomainWindowStatus.CREATED,
    )


class PendingDomainWindowRule(Protocol):
    """A rule a pending domain window must pass. Check returns its problems, or none."""

    def check(self, item: PendingDomainWindow) -> list[str]: ...


@dataclass
class PendingDomainWindowGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingDomainWindow) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class PendingDomainWindowRequiredTitleRule:
    message: str

    def check(self, item: PendingDomainWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDomainWindowAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PendingDomainWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class PendingDomainWindowValidator:
    """Runs every rule of a pending domain window."""

    rules: list[PendingDomainWindowRule]

    def validate(self, item: PendingDomainWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingDomainWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDomainWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_domain_window_validator() -> PendingDomainWindowValidator:
    return PendingDomainWindowValidator(
        rules=[PendingDomainWindowGraceDaysRangeRule(min=64, max=120), PendingDomainWindowRequiredTitleRule(message="pending domain window needs an entry"), PendingDomainWindowAllowedTitleRule(allowed=["primary", "regional", "legacy"])],
    )


class PendingDomainWindowStore(Protocol):
    """Keeps pending domain windows by code."""

    def find(self, code: str) -> PendingDomainWindow | None: ...

    def save(self, item: PendingDomainWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDomainWindow]: ...


@dataclass
class MemoryPendingDomainWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDomainWindow]
    order: list[str]

    def find(self, code: str) -> PendingDomainWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDomainWindow) -> None:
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

    def list(self) -> list[PendingDomainWindow]:
        out: list[PendingDomainWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_domain_window_store() -> PendingDomainWindowStore:
    return MemoryPendingDomainWindowStore(items={}, order=[])


@dataclass
class CachedPendingDomainWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDomainWindowStore
    entries: dict[str, PendingDomainWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDomainWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDomainWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDomainWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDomainWindow]:
        return self.inner.list()


def new_cached_pending_domain_window_store(
    inner: MemoryPendingDomainWindowStore,
    ttl: int,
    clock: Clock,
) -> PendingDomainWindowStore:
    return CachedPendingDomainWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDomainWindowQuery:
    """Selects pending domain windows. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDomainWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDomainWindow]) -> list[PendingDomainWindow]:
        matched: list[PendingDomainWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_domain_windows(
    store: PendingDomainWindowStore,
    query: PendingDomainWindowQuery,
) -> list[PendingDomainWindow]:
    return query.apply(store.list())


@dataclass
class PendingDomainWindowView:
    """How screens and exports show a pending domain window."""

    code: str
    title: str
    discount: str
    grace_days: str
    watermark: str
    status_label: str


def to_pending_domain_window_view(item: PendingDomainWindow) -> PendingDomainWindowView:
    return PendingDomainWindowView(
        code=truncate(item.code, 40),
        title=truncate(item.title, 40),
        discount=format(item.discount, ".2f"),
        grace_days=str(item.grace_days),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_pending_domain_window_views(items: list[PendingDomainWindow]) -> list[PendingDomainWindowView]:
    views: list[PendingDomainWindowView] = []
    for item in items:
        views.append(to_pending_domain_window_view(item))
    return views


def sum_pending_domain_window_view(view: PendingDomainWindowView) -> float:
    parsed_discount = float(view.discount)
    parsed_grace_days = int(view.grace_days)
    parsed_watermark = int(view.watermark)
    return parsed_discount + float(parsed_grace_days) + float(parsed_watermark)


@dataclass
class PendingDomainWindowDesk:
    """Moves pending domain windows through their life cycle and keeps a journal of what it did."""

    store: PendingDomainWindowStore
    validator: PendingDomainWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending domain window {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingDomainWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending domain window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingDomainWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_pending_domain_window_desk(store: PendingDomainWindowStore, clock: Clock) -> PendingDomainWindowDesk:
    return PendingDomainWindowDesk(
        store=store,
        validator=default_pending_domain_window_validator(),
        clock=clock,
        journal=[],
    )


def pending_domain_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_pending_domain_window_code(code: str) -> str:
    """Puts a pending domain window code in its canonical PDW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDW-"):
        return clean
    return f"PDW-{clean.replace(' ', '-')}"


def probe_pending_domain_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-domain-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_domain_window(score: float) -> str:
    """Names the band a pending domain window score falls in."""
    if score < 49.7:
        return "elevated"
    if score < 77.0:
        return "watch"
    if score < 98.8:
        return "ok"
    return "medium"
