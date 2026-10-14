"""Default tag policy items: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class DefaultTagPolicyItemStatus(StrEnum):
    """Where a default tag policy item is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultTagPolicyItem:
    """One default tag policy item, with what the planners need to act on it."""

    code: str
    title: str
    null_ratio: float
    channel: str
    capacity: int
    owner_id: str
    archived: bool
    margin: float
    status: DefaultTagPolicyItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTagPolicyItemStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultTagPolicyItemStatus) -> bool:
        match self.status:
            case DefaultTagPolicyItemStatus.REQUESTED:
                match next_:
                    case DefaultTagPolicyItemStatus.REVOKED | DefaultTagPolicyItemStatus.EXPIRED:
                        return True
                return False
            case DefaultTagPolicyItemStatus.GRANTED:
                return next_ == DefaultTagPolicyItemStatus.EXPIRED
            case DefaultTagPolicyItemStatus.REVOKED:
                return next_ == DefaultTagPolicyItemStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultTagPolicyItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default tag policy item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.capacity) * self.null_ratio, 2)

    def copy(self) -> DefaultTagPolicyItem:
        return DefaultTagPolicyItem(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            channel=self.channel,
            capacity=self.capacity,
            owner_id=self.owner_id,
            archived=self.archived,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_tag_policy_item(code: str, title: str) -> DefaultTagPolicyItem:
    """Starts a default tag policy item in status requested."""
    return DefaultTagPolicyItem(
        code=code,
        title=title,
        null_ratio=0.0,
        channel="",
        capacity=0,
        owner_id="",
        archived=False,
        margin=0.0,
        status=DefaultTagPolicyItemStatus.REQUESTED,
    )


class DefaultTagPolicyItemRule(Protocol):
    """A rule a default tag policy item must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTagPolicyItem) -> list[str]: ...


@dataclass
class DefaultTagPolicyItemCodeLengthRule:
    max_length: int

    def check(self, item: DefaultTagPolicyItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTagPolicyItemArchivedGuardRule:
    limit: float

    def check(self, item: DefaultTagPolicyItem) -> list[str]:
        if item.archived and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while archived"]
        return []


@dataclass
class DefaultTagPolicyItemTitleLengthRule:
    max_length: int

    def check(self, item: DefaultTagPolicyItem) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTagPolicyItemRequiredCodeRule:
    message: str

    def check(self, item: DefaultTagPolicyItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTagPolicyItemValidator:
    """Runs every rule of a default tag policy item."""

    rules: list[DefaultTagPolicyItemRule]

    def validate(self, item: DefaultTagPolicyItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultTagPolicyItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTagPolicyItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_tag_policy_item_validator() -> DefaultTagPolicyItemValidator:
    return DefaultTagPolicyItemValidator(
        rules=[DefaultTagPolicyItemCodeLengthRule(max_length=64), DefaultTagPolicyItemArchivedGuardRule(limit=1.9), DefaultTagPolicyItemTitleLengthRule(max_length=64), DefaultTagPolicyItemRequiredCodeRule(message="default tag policy item needs an entry")],
    )


class DefaultTagPolicyItemStore(Protocol):
    """Keeps default tag policy items by code."""

    def find(self, code: str) -> DefaultTagPolicyItem | None: ...

    def save(self, item: DefaultTagPolicyItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTagPolicyItem]: ...


@dataclass
class MemoryDefaultTagPolicyItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTagPolicyItem]
    order: list[str]

    def find(self, code: str) -> DefaultTagPolicyItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTagPolicyItem) -> None:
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

    def list(self) -> list[DefaultTagPolicyItem]:
        out: list[DefaultTagPolicyItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_tag_policy_item_store() -> DefaultTagPolicyItemStore:
    return MemoryDefaultTagPolicyItemStore(items={}, order=[])


@dataclass
class CachedDefaultTagPolicyItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTagPolicyItemStore
    entries: dict[str, DefaultTagPolicyItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTagPolicyItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTagPolicyItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTagPolicyItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTagPolicyItem]:
        return self.inner.list()


def new_cached_default_tag_policy_item_store(
    inner: MemoryDefaultTagPolicyItemStore,
    ttl: int,
    clock: Clock,
) -> DefaultTagPolicyItemStore:
    return CachedDefaultTagPolicyItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTagPolicyItemQuery:
    """Selects default tag policy items. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTagPolicyItem) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTagPolicyItem]) -> list[DefaultTagPolicyItem]:
        matched: list[DefaultTagPolicyItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_tag_policy_items(
    store: DefaultTagPolicyItemStore,
    query: DefaultTagPolicyItemQuery,
) -> list[DefaultTagPolicyItem]:
    return query.apply(store.list())


@dataclass
class DefaultTagPolicyItemView:
    """How screens and exports show a default tag policy item."""

    code_text: str
    title: str
    null_ratio: str
    channel_text: str
    capacity: str
    owner_id: str
    archived_text: str
    margin_text: str
    status_label: str


def to_default_tag_policy_item_view(item: DefaultTagPolicyItem) -> DefaultTagPolicyItemView:
    return DefaultTagPolicyItemView(
        code_text=item.code,
        title=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        channel_text=item.channel,
        capacity=str(item.capacity),
        owner_id=item.owner_id,
        archived_text=f"{item.archived}",
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_tag_policy_item_views(items: list[DefaultTagPolicyItem]) -> list[DefaultTagPolicyItemView]:
    views: list[DefaultTagPolicyItemView] = []
    for item in items:
        views.append(to_default_tag_policy_item_view(item))
    return views


def sum_default_tag_policy_item_view(view: DefaultTagPolicyItemView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_capacity = int(view.capacity)
    parsed_margin = float(view.margin_text)
    return parsed_null_ratio + float(parsed_capacity) + parsed_margin


@dataclass
class DefaultTagPolicyItemManager:
    """Moves default tag policy items through their life cycle and keeps a journal of what it did."""

    store: DefaultTagPolicyItemStore
    validator: DefaultTagPolicyItemValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default tag policy item {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultTagPolicyItemStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default tag policy item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultTagPolicyItemStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_default_tag_policy_item_manager(
    store: DefaultTagPolicyItemStore,
    clock: Clock,
) -> DefaultTagPolicyItemManager:
    return DefaultTagPolicyItemManager(
        store=store,
        validator=default_default_tag_policy_item_validator(),
        clock=clock,
        journal=[],
    )


def default_tag_policy_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8589.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8589.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_default_tag_policy_item_code(code: str) -> str:
    """Puts a default tag policy item code in its canonical DTPI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DTPI-"):
        return clean
    return f"DTPI-{clean.replace(' ', '-')}"
