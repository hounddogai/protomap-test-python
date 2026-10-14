"""Rolling cursor targets: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RollingCursorTargetStatus(StrEnum):
    """Where a rolling cursor target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingCursorTarget:
    """One rolling cursor target, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    bytes_scanned: int
    approved: bool
    attributes: dict[str, str]
    locale: str
    watermark: int
    schema_version: int
    retries: int
    status: RollingCursorTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCursorTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingCursorTargetStatus) -> bool:
        match self.status:
            case RollingCursorTargetStatus.PROPOSED:
                return next_ == RollingCursorTargetStatus.REJECTED or next_ == RollingCursorTargetStatus.WITHDRAWN
            case RollingCursorTargetStatus.APPROVED:
                return next_ == RollingCursorTargetStatus.REJECTED or next_ == RollingCursorTargetStatus.WITHDRAWN
            case RollingCursorTargetStatus.REJECTED:
                match next_:
                    case RollingCursorTargetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingCursorTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling cursor target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'rolling cursor target'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.watermark) - float(self.schema_version), 2)

    def copy(self) -> RollingCursorTarget:
        return RollingCursorTarget(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            bytes_scanned=self.bytes_scanned,
            approved=self.approved,
            attributes=self.attributes,
            locale=self.locale,
            watermark=self.watermark,
            schema_version=self.schema_version,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_cursor_target(code: str, name: str) -> RollingCursorTarget:
    """Starts a rolling cursor target in status proposed."""
    return RollingCursorTarget(
        code=code,
        name=name,
        freshness_hours=0,
        bytes_scanned=0,
        approved=False,
        attributes={},
        locale="",
        watermark=0,
        schema_version=0,
        retries=0,
        status=RollingCursorTargetStatus.PROPOSED,
    )


class RollingCursorTargetRule(Protocol):
    """A rule a rolling cursor target must pass. Check returns its problems, or none."""

    def check(self, item: RollingCursorTarget) -> list[str]: ...


@dataclass
class RollingCursorTargetNameLengthRule:
    max_length: int

    def check(self, item: RollingCursorTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCursorTargetCodeLengthRule:
    max_length: int

    def check(self, item: RollingCursorTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCursorTargetCodePrefixRule:
    prefix: str

    def check(self, item: RollingCursorTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingCursorTargetFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RollingCursorTarget) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class RollingCursorTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingCursorTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class RollingCursorTargetValidator:
    """Runs every rule of a rolling cursor target."""

    rules: list[RollingCursorTargetRule]

    def validate(self, item: RollingCursorTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingCursorTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCursorTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_cursor_target_validator() -> RollingCursorTargetValidator:
    return RollingCursorTargetValidator(
        rules=[RollingCursorTargetNameLengthRule(max_length=86400), RollingCursorTargetCodeLengthRule(max_length=16), RollingCursorTargetCodePrefixRule(prefix="X"), RollingCursorTargetFreshnessHoursRangeRule(min=1000, max=1000), RollingCursorTargetAllowedCodeRule(allowed=["rolling", "manual"])],
    )


class RollingCursorTargetStore(Protocol):
    """Keeps rolling cursor targets by code."""

    def find(self, code: str) -> RollingCursorTarget | None: ...

    def save(self, item: RollingCursorTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCursorTarget]: ...


@dataclass
class MemoryRollingCursorTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCursorTarget]
    order: list[str]

    def find(self, code: str) -> RollingCursorTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCursorTarget) -> None:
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

    def list(self) -> list[RollingCursorTarget]:
        out: list[RollingCursorTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_cursor_target_store() -> RollingCursorTargetStore:
    return MemoryRollingCursorTargetStore(items={}, order=[])


@dataclass
class CachedRollingCursorTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCursorTargetStore
    entries: dict[str, RollingCursorTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCursorTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCursorTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCursorTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCursorTarget]:
        return self.inner.list()


def new_cached_rolling_cursor_target_store(
    inner: MemoryRollingCursorTargetStore,
    ttl: int,
    clock: Clock,
) -> RollingCursorTargetStore:
    return CachedRollingCursorTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingCursorTargetQuery:
    """Selects rolling cursor targets. Empty fields match all."""

    locale: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCursorTarget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCursorTarget]) -> list[RollingCursorTarget]:
        matched: list[RollingCursorTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_cursor_targets(
    store: RollingCursorTargetStore,
    query: RollingCursorTargetQuery,
) -> list[RollingCursorTarget]:
    return query.apply(store.list())


def rolling_cursor_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_rolling_cursor_target(score: float) -> str:
    """Names the band a rolling cursor target score falls in."""
    if score < 29.2:
        return "critical"
    if score < 38.1:
        return "elevated"
    if score < 74.6:
        return "low"
    return "watch"


def normalize_rolling_cursor_target_code(code: str) -> str:
    """Puts a rolling cursor target code in its canonical RCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCT-"):
        return clean
    return f"RCT-{clean.replace(' ', '-')}"
