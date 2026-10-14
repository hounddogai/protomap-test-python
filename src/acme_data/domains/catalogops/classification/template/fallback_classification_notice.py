"""Fallback classification notices: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackClassificationNoticeStatus(StrEnum):
    """Where a fallback classification notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackClassificationNotice:
    """One fallback classification notice, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    attributes: dict[str, str]
    title: str
    bytes_scanned: int
    column: str
    duration_minutes: int
    grace_days: int
    schema_version: int
    floor_value: float
    status: FallbackClassificationNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackClassificationNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackClassificationNoticeStatus) -> bool:
        match self.status:
            case FallbackClassificationNoticeStatus.REQUESTED:
                return next_ == FallbackClassificationNoticeStatus.REVOKED or next_ == FallbackClassificationNoticeStatus.EXPIRED
            case FallbackClassificationNoticeStatus.GRANTED:
                match next_:
                    case FallbackClassificationNoticeStatus.EXPIRED:
                        return True
                return False
            case FallbackClassificationNoticeStatus.REVOKED:
                return next_ == FallbackClassificationNoticeStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackClassificationNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback classification notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.schema_version) - self.floor_value, 2)

    def copy(self) -> FallbackClassificationNotice:
        return FallbackClassificationNotice(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            attributes=self.attributes,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            column=self.column,
            duration_minutes=self.duration_minutes,
            grace_days=self.grace_days,
            schema_version=self.schema_version,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_classification_notice(code: str, name: str) -> FallbackClassificationNotice:
    """Starts a fallback classification notice in status requested."""
    return FallbackClassificationNotice(
        code=code,
        name=name,
        sample_rate=0.0,
        attributes={},
        title="",
        bytes_scanned=0,
        column="",
        duration_minutes=0,
        grace_days=0,
        schema_version=0,
        floor_value=0.0,
        status=FallbackClassificationNoticeStatus.REQUESTED,
    )


class FallbackClassificationNoticeRule(Protocol):
    """A rule a fallback classification notice must pass. Check returns its problems, or none."""

    def check(self, item: FallbackClassificationNotice) -> list[str]: ...


@dataclass
class FallbackClassificationNoticeDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackClassificationNotice) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackClassificationNoticeRequiredColumnRule:
    message: str

    def check(self, item: FallbackClassificationNotice) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackClassificationNoticeCodePrefixRule:
    prefix: str

    def check(self, item: FallbackClassificationNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackClassificationNoticeRequiredTitleRule:
    message: str

    def check(self, item: FallbackClassificationNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackClassificationNoticeValidator:
    """Runs every rule of a fallback classification notice."""

    rules: list[FallbackClassificationNoticeRule]

    def validate(self, item: FallbackClassificationNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackClassificationNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackClassificationNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_classification_notice_validator() -> FallbackClassificationNoticeValidator:
    return FallbackClassificationNoticeValidator(
        rules=[FallbackClassificationNoticeDurationMinutesRangeRule(min=32, max=120), FallbackClassificationNoticeRequiredColumnRule(message="fallback classification notice needs this field"), FallbackClassificationNoticeCodePrefixRule(prefix="Q"), FallbackClassificationNoticeRequiredTitleRule(message="fallback classification notice needs an entry")],
    )


class FallbackClassificationNoticeStore(Protocol):
    """Keeps fallback classification notices by code."""

    def find(self, code: str) -> FallbackClassificationNotice | None: ...

    def save(self, item: FallbackClassificationNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackClassificationNotice]: ...


@dataclass
class MemoryFallbackClassificationNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackClassificationNotice]
    order: list[str]

    def find(self, code: str) -> FallbackClassificationNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackClassificationNotice) -> None:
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

    def list(self) -> list[FallbackClassificationNotice]:
        out: list[FallbackClassificationNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_classification_notice_store() -> FallbackClassificationNoticeStore:
    return MemoryFallbackClassificationNoticeStore(items={}, order=[])


@dataclass
class CachedFallbackClassificationNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackClassificationNoticeStore
    entries: dict[str, FallbackClassificationNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackClassificationNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackClassificationNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackClassificationNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackClassificationNotice]:
        return self.inner.list()


def new_cached_fallback_classification_notice_store(
    inner: MemoryFallbackClassificationNoticeStore,
    ttl: int,
    clock: Clock,
) -> FallbackClassificationNoticeStore:
    return CachedFallbackClassificationNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackClassificationNoticeQuery:
    """Selects fallback classification notices. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackClassificationNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackClassificationNotice]) -> list[FallbackClassificationNotice]:
        matched: list[FallbackClassificationNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_classification_notices(
    store: FallbackClassificationNoticeStore,
    query: FallbackClassificationNoticeQuery,
) -> list[FallbackClassificationNotice]:
    return query.apply(store.list())


@dataclass
class FallbackClassificationNoticeView:
    """How screens and exports show a fallback classification notice."""

    code: str
    name: str
    sample_rate: str
    title: str
    bytes_scanned: str
    column: str
    duration_minutes: str
    grace_days_text: str
    schema_version_text: str
    floor_value: str
    status_label: str


def to_fallback_classification_notice_view(item: FallbackClassificationNotice) -> FallbackClassificationNoticeView:
    return FallbackClassificationNoticeView(
        code=truncate(item.code, 64),
        name=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        title=item.title,
        bytes_scanned=str(item.bytes_scanned),
        column=item.column,
        duration_minutes=str(item.duration_minutes),
        grace_days_text=str(item.grace_days),
        schema_version_text=str(item.schema_version),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_classification_notice_views(
    items: list[FallbackClassificationNotice],
) -> list[FallbackClassificationNoticeView]:
    views: list[FallbackClassificationNoticeView] = []
    for item in items:
        views.append(to_fallback_classification_notice_view(item))
    return views


def sum_fallback_classification_notice_view(view: FallbackClassificationNoticeView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_sample_rate + float(parsed_bytes_scanned) + float(parsed_duration_minutes)


def merge_fallback_classification_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_fallback_classification_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-classification-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_fallback_classification_notice_code(code: str) -> str:
    """Puts a fallback classification notice code in its canonical FCN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCN-"):
        return clean
    return f"FCN-{clean.replace(' ', '-')}"


def fallback_classification_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
