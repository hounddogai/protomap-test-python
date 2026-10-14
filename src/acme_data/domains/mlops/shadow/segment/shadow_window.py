"""Shadow windows: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ShadowWindowStatus(StrEnum):
    """Where a shadow window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ShadowWindow:
    """A shadow window. Its code is unique within a tenant."""

    code: str
    title: str
    approved: bool
    external_ref: str
    watermark: int
    priority: int
    channel: str
    label: str
    archived: bool
    status: ShadowWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ShadowWindowStatus) -> bool:
        match self.status:
            case ShadowWindowStatus.REQUESTED:
                match next_:
                    case ShadowWindowStatus.REVOKED:
                        return True
                return False
            case ShadowWindowStatus.GRANTED:
                match next_:
                    case ShadowWindowStatus.EXPIRED:
                        return True
                return False
            case ShadowWindowStatus.REVOKED:
                return next_ == ShadowWindowStatus.EXPIRED
        return False

    def move_to(self, next_: ShadowWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.priority) + float(self.watermark), 2)

    def copy(self) -> ShadowWindow:
        return ShadowWindow(
            code=self.code,
            title=self.title,
            approved=self.approved,
            external_ref=self.external_ref,
            watermark=self.watermark,
            priority=self.priority,
            channel=self.channel,
            label=self.label,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_shadow_window(code: str, title: str) -> ShadowWindow:
    """Starts a shadow window in status requested."""
    return ShadowWindow(
        code=code,
        title=title,
        approved=False,
        external_ref="",
        watermark=0,
        priority=0,
        channel="",
        label="",
        archived=False,
        status=ShadowWindowStatus.REQUESTED,
    )


class ShadowWindowRule(Protocol):
    """A rule a shadow window must pass. Check returns its problems, or none."""

    def check(self, item: ShadowWindow) -> list[str]: ...


@dataclass
class ShadowWindowTitleLengthRule:
    max_length: int

    def check(self, item: ShadowWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowWindowCodeLengthRule:
    max_length: int

    def check(self, item: ShadowWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowWindowChannelLengthRule:
    max_length: int

    def check(self, item: ShadowWindow) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowWindowValidator:
    """Runs every rule of a shadow window."""

    rules: list[ShadowWindowRule]

    def validate(self, item: ShadowWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_window_validator() -> ShadowWindowValidator:
    return ShadowWindowValidator(
        rules=[ShadowWindowTitleLengthRule(max_length=3600), ShadowWindowCodeLengthRule(max_length=3600), ShadowWindowChannelLengthRule(max_length=86400)],
    )


class ShadowWindowStore(Protocol):
    """Keeps shadow windows by code."""

    def find(self, code: str) -> ShadowWindow | None: ...

    def save(self, item: ShadowWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowWindow]: ...


@dataclass
class MemoryShadowWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowWindow]
    order: list[str]

    def find(self, code: str) -> ShadowWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowWindow) -> None:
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

    def list(self) -> list[ShadowWindow]:
        out: list[ShadowWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_window_store() -> ShadowWindowStore:
    return MemoryShadowWindowStore(items={}, order=[])


@dataclass
class CachedShadowWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowWindowStore
    entries: dict[str, ShadowWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowWindow]:
        return self.inner.list()


def new_cached_shadow_window_store(inner: MemoryShadowWindowStore, ttl: int, clock: Clock) -> ShadowWindowStore:
    return CachedShadowWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowWindowQuery:
    """Selects shadow windows. Empty fields match all."""

    channel: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowWindow) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowWindow]) -> list[ShadowWindow]:
        matched: list[ShadowWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_windows(store: ShadowWindowStore, query: ShadowWindowQuery) -> list[ShadowWindow]:
    return query.apply(store.list())


@dataclass
class ShadowWindowView:
    """How screens and exports show a shadow window."""

    code: str
    title: str
    approved: str
    external_ref: str
    watermark: str
    priority_text: str
    channel: str
    label_text: str
    archived: str
    status_label: str


def to_shadow_window_view(item: ShadowWindow) -> ShadowWindowView:
    return ShadowWindowView(
        code=item.code,
        title=item.title,
        approved=f"{item.approved}",
        external_ref=truncate(item.external_ref, 80),
        watermark=str(item.watermark),
        priority_text=str(item.priority),
        channel=item.channel,
        label_text=item.label,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_shadow_window_views(items: list[ShadowWindow]) -> list[ShadowWindowView]:
    views: list[ShadowWindowView] = []
    for item in items:
        views.append(to_shadow_window_view(item))
    return views


def sum_shadow_window_view(view: ShadowWindowView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_priority = int(view.priority_text)
    return float(parsed_watermark) + float(parsed_priority)


def probe_shadow_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_shadow_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
