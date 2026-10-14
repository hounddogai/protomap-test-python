"""Rolling masking rule overrides: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class RollingMaskingRuleOverrideStatus(StrEnum):
    """Where a rolling masking rule override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingMaskingRuleOverride:
    """One rolling masking rule override, with what the planners need to act on it."""

    code: str
    name: str
    description: str
    attributes: dict[str, str]
    expires_at: int
    pinned: bool
    status: RollingMaskingRuleOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMaskingRuleOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingMaskingRuleOverrideStatus) -> bool:
        match self.status:
            case RollingMaskingRuleOverrideStatus.DRAFT:
                return next_ == RollingMaskingRuleOverrideStatus.SUSPENDED
            case RollingMaskingRuleOverrideStatus.PENDING:
                match next_:
                    case RollingMaskingRuleOverrideStatus.ACTIVE:
                        return True
                return False
            case RollingMaskingRuleOverrideStatus.ACTIVE:
                match next_:
                    case RollingMaskingRuleOverrideStatus.SUSPENDED:
                        return True
                return False
            case RollingMaskingRuleOverrideStatus.SUSPENDED:
                match next_:
                    case RollingMaskingRuleOverrideStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingMaskingRuleOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling masking rule override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> RollingMaskingRuleOverride:
        return RollingMaskingRuleOverride(
            code=self.code,
            name=self.name,
            description=self.description,
            attributes=self.attributes,
            expires_at=self.expires_at,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_masking_rule_override(code: str, name: str) -> RollingMaskingRuleOverride:
    """Starts a rolling masking rule override in status draft."""
    return RollingMaskingRuleOverride(
        code=code,
        name=name,
        description="",
        attributes={},
        expires_at=0,
        pinned=False,
        status=RollingMaskingRuleOverrideStatus.DRAFT,
    )


class RollingMaskingRuleOverrideRule(Protocol):
    """A rule a rolling masking rule override must pass. Check returns its problems, or none."""

    def check(self, item: RollingMaskingRuleOverride) -> list[str]: ...


@dataclass
class RollingMaskingRuleOverrideNameLengthRule:
    max_length: int

    def check(self, item: RollingMaskingRuleOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMaskingRuleOverrideRequiredCodeRule:
    message: str

    def check(self, item: RollingMaskingRuleOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMaskingRuleOverrideCodeLengthRule:
    max_length: int

    def check(self, item: RollingMaskingRuleOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMaskingRuleOverrideDescriptionLengthRule:
    max_length: int

    def check(self, item: RollingMaskingRuleOverride) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMaskingRuleOverrideRequiredDescriptionRule:
    message: str

    def check(self, item: RollingMaskingRuleOverride) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMaskingRuleOverrideRequiredNameRule:
    message: str

    def check(self, item: RollingMaskingRuleOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMaskingRuleOverrideValidator:
    """Runs every rule of a rolling masking rule override."""

    rules: list[RollingMaskingRuleOverrideRule]

    def validate(self, item: RollingMaskingRuleOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingMaskingRuleOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMaskingRuleOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_masking_rule_override_validator() -> RollingMaskingRuleOverrideValidator:
    return RollingMaskingRuleOverrideValidator(
        rules=[RollingMaskingRuleOverrideNameLengthRule(max_length=3600), RollingMaskingRuleOverrideRequiredCodeRule(message="rolling masking rule override needs a value"), RollingMaskingRuleOverrideCodeLengthRule(max_length=86400), RollingMaskingRuleOverrideDescriptionLengthRule(max_length=80), RollingMaskingRuleOverrideRequiredDescriptionRule(message="rolling masking rule override needs this field"), RollingMaskingRuleOverrideRequiredNameRule(message="rolling masking rule override needs this field")],
    )


class RollingMaskingRuleOverrideStore(Protocol):
    """Keeps rolling masking rule overrides by code."""

    def find(self, code: str) -> RollingMaskingRuleOverride | None: ...

    def save(self, item: RollingMaskingRuleOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMaskingRuleOverride]: ...


@dataclass
class MemoryRollingMaskingRuleOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMaskingRuleOverride]
    order: list[str]

    def find(self, code: str) -> RollingMaskingRuleOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMaskingRuleOverride) -> None:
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

    def list(self) -> list[RollingMaskingRuleOverride]:
        out: list[RollingMaskingRuleOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_masking_rule_override_store() -> RollingMaskingRuleOverrideStore:
    return MemoryRollingMaskingRuleOverrideStore(items={}, order=[])


@dataclass
class CachedRollingMaskingRuleOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMaskingRuleOverrideStore
    entries: dict[str, RollingMaskingRuleOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMaskingRuleOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMaskingRuleOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMaskingRuleOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMaskingRuleOverride]:
        return self.inner.list()


def new_cached_rolling_masking_rule_override_store(
    inner: MemoryRollingMaskingRuleOverrideStore,
    ttl: int,
    clock: Clock,
) -> RollingMaskingRuleOverrideStore:
    return CachedRollingMaskingRuleOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMaskingRuleOverrideQuery:
    """Selects rolling masking rule overrides. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMaskingRuleOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMaskingRuleOverride]) -> list[RollingMaskingRuleOverride]:
        matched: list[RollingMaskingRuleOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_masking_rule_overrides(
    store: RollingMaskingRuleOverrideStore,
    query: RollingMaskingRuleOverrideQuery,
) -> list[RollingMaskingRuleOverride]:
    return query.apply(store.list())


@dataclass
class RollingMaskingRuleOverrideView:
    """How screens and exports show a rolling masking rule override."""

    code: str
    name_text: str
    description: str
    expires_at: str
    pinned: str
    status_label: str


def to_rolling_masking_rule_override_view(item: RollingMaskingRuleOverride) -> RollingMaskingRuleOverrideView:
    return RollingMaskingRuleOverrideView(
        code=item.code,
        name_text=item.name,
        description=truncate(item.description, 64),
        expires_at=str(item.expires_at),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_masking_rule_override_views(
    items: list[RollingMaskingRuleOverride],
) -> list[RollingMaskingRuleOverrideView]:
    views: list[RollingMaskingRuleOverrideView] = []
    for item in items:
        views.append(to_rolling_masking_rule_override_view(item))
    return views


def sum_rolling_masking_rule_override_view(view: RollingMaskingRuleOverrideView) -> float:
    parsed_expires_at = int(view.expires_at)
    return float(parsed_expires_at)


def classify_rolling_masking_rule_override(score: float) -> str:
    """Names the band a rolling masking rule override score falls in."""
    if score < 37.5:
        return "critical"
    if score < 58.4:
        return "medium"
    return "minimal"


def merge_rolling_masking_rule_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_masking_rule_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
