"""Manual consent notices: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ManualConsentNoticeStatus(StrEnum):
    """Where a manual consent notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualConsentNotice:
    """A manual consent notice as the consent team keeps it."""

    code: str
    label: str
    margin: float
    created_at: int
    rate: float
    timezone: str
    status: ManualConsentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsentNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualConsentNoticeStatus) -> bool:
        match self.status:
            case ManualConsentNoticeStatus.OPEN:
                return next_ == ManualConsentNoticeStatus.IN_REVIEW or next_ == ManualConsentNoticeStatus.REOPENED
            case ManualConsentNoticeStatus.IN_REVIEW:
                match next_:
                    case ManualConsentNoticeStatus.REOPENED:
                        return True
                return False
            case ManualConsentNoticeStatus.RESOLVED:
                return next_ == ManualConsentNoticeStatus.REOPENED or next_ == ManualConsentNoticeStatus.ARCHIVED
            case ManualConsentNoticeStatus.REOPENED:
                return next_ == ManualConsentNoticeStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualConsentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consent notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(self.margin + self.rate, 2)

    def copy(self) -> ManualConsentNotice:
        return ManualConsentNotice(
            code=self.code,
            label=self.label,
            margin=self.margin,
            created_at=self.created_at,
            rate=self.rate,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_consent_notice(code: str, label: str) -> ManualConsentNotice:
    """Starts a manual consent notice in status open."""
    return ManualConsentNotice(
        code=code,
        label=label,
        margin=0.0,
        created_at=0,
        rate=0.0,
        timezone="",
        status=ManualConsentNoticeStatus.OPEN,
    )


class ManualConsentNoticeRule(Protocol):
    """A rule a manual consent notice must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsentNotice) -> list[str]: ...


@dataclass
class ManualConsentNoticeRequiredCodeRule:
    message: str

    def check(self, item: ManualConsentNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsentNoticeRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualConsentNotice) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualConsentNoticeMarginRangeRule:
    min: float
    max: float

    def check(self, item: ManualConsentNotice) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ManualConsentNoticeRequiredLabelRule:
    message: str

    def check(self, item: ManualConsentNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsentNoticeTimezoneLengthRule:
    max_length: int

    def check(self, item: ManualConsentNotice) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsentNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualConsentNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class ManualConsentNoticeValidator:
    """Runs every rule of a manual consent notice."""

    rules: list[ManualConsentNoticeRule]

    def validate(self, item: ManualConsentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualConsentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consent_notice_validator() -> ManualConsentNoticeValidator:
    return ManualConsentNoticeValidator(
        rules=[ManualConsentNoticeRequiredCodeRule(message="manual consent notice needs this field"), ManualConsentNoticeRateRangeRule(min=2.2, max=4643.8), ManualConsentNoticeMarginRangeRule(min=6.4, max=3558.9), ManualConsentNoticeRequiredLabelRule(message="manual consent notice needs a value"), ManualConsentNoticeTimezoneLengthRule(max_length=3600), ManualConsentNoticeAllowedCodeRule(allowed=[])],
    )


class ManualConsentNoticeStore(Protocol):
    """Keeps manual consent notices by code."""

    def find(self, code: str) -> ManualConsentNotice | None: ...

    def save(self, item: ManualConsentNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConsentNotice]: ...


@dataclass
class MemoryManualConsentNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConsentNotice]
    order: list[str]

    def find(self, code: str) -> ManualConsentNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConsentNotice) -> None:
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

    def list(self) -> list[ManualConsentNotice]:
        out: list[ManualConsentNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_consent_notice_store() -> ManualConsentNoticeStore:
    return MemoryManualConsentNoticeStore(items={}, order=[])


@dataclass
class CachedManualConsentNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConsentNoticeStore
    entries: dict[str, ManualConsentNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConsentNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConsentNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConsentNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConsentNotice]:
        return self.inner.list()


def new_cached_manual_consent_notice_store(
    inner: MemoryManualConsentNoticeStore,
    ttl: int,
    clock: Clock,
) -> ManualConsentNoticeStore:
    return CachedManualConsentNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConsentNoticeQuery:
    """Selects manual consent notices. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConsentNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConsentNotice]) -> list[ManualConsentNotice]:
        matched: list[ManualConsentNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_consent_notices(
    store: ManualConsentNoticeStore,
    query: ManualConsentNoticeQuery,
) -> list[ManualConsentNotice]:
    return query.apply(store.list())


@dataclass
class ManualConsentNoticeView:
    """How screens and exports show a manual consent notice."""

    code: str
    label: str
    margin: str
    created_at: str
    rate_text: str
    timezone: str
    status_label: str


def to_manual_consent_notice_view(item: ManualConsentNotice) -> ManualConsentNoticeView:
    return ManualConsentNoticeView(
        code=truncate(item.code, 64),
        label=item.label,
        margin=format(item.margin, ".2f"),
        created_at=str(item.created_at),
        rate_text=format(item.rate, ".2f"),
        timezone=truncate(item.timezone, 120),
        status_label=f"{item.status}".upper(),
    )


def to_manual_consent_notice_views(items: list[ManualConsentNotice]) -> list[ManualConsentNoticeView]:
    views: list[ManualConsentNoticeView] = []
    for item in items:
        views.append(to_manual_consent_notice_view(item))
    return views


def sum_manual_consent_notice_view(view: ManualConsentNoticeView) -> float:
    parsed_margin = float(view.margin)
    parsed_created_at = int(view.created_at)
    parsed_rate = float(view.rate_text)
    return parsed_margin + float(parsed_created_at) + parsed_rate


def manual_consent_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_manual_consent_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_consent_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_consent_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50931.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50931.0:
            break
        spent += amount
        accepted += 1
    return accepted
