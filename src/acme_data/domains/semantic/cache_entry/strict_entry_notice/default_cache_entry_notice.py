"""Default cache entry notices: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.rolling_path_rollup.global_join_path_rollup import (
    GlobalJoinPathRollup,
    global_join_path_rollup_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class DefaultCacheEntryNoticeStatus(StrEnum):
    """Where a default cache entry notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultCacheEntryNotice:
    """A default cache entry notice. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    label: str
    archived: bool
    status: DefaultCacheEntryNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCacheEntryNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultCacheEntryNoticeStatus) -> bool:
        match self.status:
            case DefaultCacheEntryNoticeStatus.NEW:
                return next_ == DefaultCacheEntryNoticeStatus.RUNNING or next_ == DefaultCacheEntryNoticeStatus.FAILED
            case DefaultCacheEntryNoticeStatus.QUEUED:
                match next_:
                    case DefaultCacheEntryNoticeStatus.FAILED:
                        return True
                return False
            case DefaultCacheEntryNoticeStatus.RUNNING:
                return next_ == DefaultCacheEntryNoticeStatus.DONE
            case DefaultCacheEntryNoticeStatus.DONE:
                return next_ == DefaultCacheEntryNoticeStatus.FAILED
        return False

    def move_to(self, next_: DefaultCacheEntryNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cache entry notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> DefaultCacheEntryNotice:
        return DefaultCacheEntryNotice(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            label=self.label,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_cache_entry_notice(code: str, title: str) -> DefaultCacheEntryNotice:
    """Starts a default cache entry notice in status new."""
    return DefaultCacheEntryNotice(
        code=code,
        title=title,
        bytes_scanned=0,
        label="",
        archived=False,
        status=DefaultCacheEntryNoticeStatus.NEW,
    )


class DefaultCacheEntryNoticeRule(Protocol):
    """A rule a default cache entry notice must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCacheEntryNotice) -> list[str]: ...


@dataclass
class DefaultCacheEntryNoticeRequiredLabelRule:
    message: str

    def check(self, item: DefaultCacheEntryNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCacheEntryNoticeCodeLengthRule:
    max_length: int

    def check(self, item: DefaultCacheEntryNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCacheEntryNoticeBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCacheEntryNotice) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultCacheEntryNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultCacheEntryNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class DefaultCacheEntryNoticeTitleLengthRule:
    max_length: int

    def check(self, item: DefaultCacheEntryNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCacheEntryNoticeLabelLengthRule:
    max_length: int

    def check(self, item: DefaultCacheEntryNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCacheEntryNoticeValidator:
    """Runs every rule of a default cache entry notice."""

    rules: list[DefaultCacheEntryNoticeRule]

    def validate(self, item: DefaultCacheEntryNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCacheEntryNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCacheEntryNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cache_entry_notice_validator() -> DefaultCacheEntryNoticeValidator:
    return DefaultCacheEntryNoticeValidator(
        rules=[DefaultCacheEntryNoticeRequiredLabelRule(message="default cache entry notice needs a value"), DefaultCacheEntryNoticeCodeLengthRule(max_length=80), DefaultCacheEntryNoticeBytesScannedRangeRule(min=64, max=120), DefaultCacheEntryNoticeAllowedCodeRule(allowed=["capped", "primary"]), DefaultCacheEntryNoticeTitleLengthRule(max_length=1000), DefaultCacheEntryNoticeLabelLengthRule(max_length=3600)],
    )


class DefaultCacheEntryNoticeStore(Protocol):
    """Keeps default cache entry notices by code."""

    def find(self, code: str) -> DefaultCacheEntryNotice | None: ...

    def save(self, item: DefaultCacheEntryNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCacheEntryNotice]: ...


@dataclass
class MemoryDefaultCacheEntryNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCacheEntryNotice]
    order: list[str]

    def find(self, code: str) -> DefaultCacheEntryNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCacheEntryNotice) -> None:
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

    def list(self) -> list[DefaultCacheEntryNotice]:
        out: list[DefaultCacheEntryNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cache_entry_notice_store() -> DefaultCacheEntryNoticeStore:
    return MemoryDefaultCacheEntryNoticeStore(items={}, order=[])


@dataclass
class CachedDefaultCacheEntryNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCacheEntryNoticeStore
    entries: dict[str, DefaultCacheEntryNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCacheEntryNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCacheEntryNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCacheEntryNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCacheEntryNotice]:
        return self.inner.list()


def new_cached_default_cache_entry_notice_store(
    inner: MemoryDefaultCacheEntryNoticeStore,
    ttl: int,
    clock: Clock,
) -> DefaultCacheEntryNoticeStore:
    return CachedDefaultCacheEntryNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCacheEntryNoticeQuery:
    """Selects default cache entry notices. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCacheEntryNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCacheEntryNotice]) -> list[DefaultCacheEntryNotice]:
        matched: list[DefaultCacheEntryNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cache_entry_notices(
    store: DefaultCacheEntryNoticeStore,
    query: DefaultCacheEntryNoticeQuery,
) -> list[DefaultCacheEntryNotice]:
    return query.apply(store.list())


@dataclass
class DefaultCacheEntryNoticeView:
    """How screens and exports show a default cache entry notice."""

    code_text: str
    title: str
    bytes_scanned: str
    label_text: str
    archived: str
    status_label: str


def to_default_cache_entry_notice_view(item: DefaultCacheEntryNotice) -> DefaultCacheEntryNoticeView:
    return DefaultCacheEntryNoticeView(
        code_text=item.code,
        title=item.title,
        bytes_scanned=str(item.bytes_scanned),
        label_text=item.label,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_default_cache_entry_notice_views(items: list[DefaultCacheEntryNotice]) -> list[DefaultCacheEntryNoticeView]:
    views: list[DefaultCacheEntryNoticeView] = []
    for item in items:
        views.append(to_default_cache_entry_notice_view(item))
    return views


def sum_default_cache_entry_notice_view(view: DefaultCacheEntryNoticeView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


def normalize_default_cache_entry_notice_code(code: str) -> str:
    """Puts a default cache entry notice code in its canonical DCEN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCEN-"):
        return clean
    return f"DCEN-{clean.replace(' ', '-')}"


def merge_default_cache_entry_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_cache_entry_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_global_join_path_rollups_for_notice(items: list[GlobalJoinPathRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_default_cache_entry_notices_from_rollup(
    items: list[GlobalJoinPathRollup],
) -> list[DefaultCacheEntryNotice]:
    out: list[DefaultCacheEntryNotice] = []
    for item in items:
        derived = new_default_cache_entry_notice(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_default_cache_entry_notice(item: DefaultCacheEntryNotice) -> str:
    return global_join_path_rollup_bucket(item.measured_value())
