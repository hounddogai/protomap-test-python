"""Capped consumer lag windows: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class CappedConsumerLagWindowStatus(StrEnum):
    """Where a capped consumer lag window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedConsumerLagWindow:
    """A capped consumer lag window. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    feature_name: str
    source: str
    status: CappedConsumerLagWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedConsumerLagWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedConsumerLagWindowStatus) -> bool:
        match self.status:
            case CappedConsumerLagWindowStatus.PROPOSED:
                return next_ == CappedConsumerLagWindowStatus.APPROVED or next_ == CappedConsumerLagWindowStatus.WITHDRAWN
            case CappedConsumerLagWindowStatus.APPROVED:
                return next_ == CappedConsumerLagWindowStatus.WITHDRAWN
            case CappedConsumerLagWindowStatus.REJECTED:
                return next_ == CappedConsumerLagWindowStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedConsumerLagWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped consumer lag window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped consumer lag window'} {self.code}"

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> CappedConsumerLagWindow:
        return CappedConsumerLagWindow(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            feature_name=self.feature_name,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_capped_consumer_lag_window(code: str, label: str) -> CappedConsumerLagWindow:
    """Starts a capped consumer lag window in status proposed."""
    return CappedConsumerLagWindow(
        code=code,
        label=label,
        ratio=0.0,
        feature_name="",
        source="",
        status=CappedConsumerLagWindowStatus.PROPOSED,
    )


class CappedConsumerLagWindowRule(Protocol):
    """A rule a capped consumer lag window must pass. Check returns its problems, or none."""

    def check(self, item: CappedConsumerLagWindow) -> list[str]: ...


@dataclass
class CappedConsumerLagWindowCodeLengthRule:
    max_length: int

    def check(self, item: CappedConsumerLagWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedConsumerLagWindowRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedConsumerLagWindow) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedConsumerLagWindowFeatureNameLengthRule:
    max_length: int

    def check(self, item: CappedConsumerLagWindow) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedConsumerLagWindowRequiredFeatureNameRule:
    message: str

    def check(self, item: CappedConsumerLagWindow) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConsumerLagWindowCodePrefixRule:
    prefix: str

    def check(self, item: CappedConsumerLagWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedConsumerLagWindowValidator:
    """Runs every rule of a capped consumer lag window."""

    rules: list[CappedConsumerLagWindowRule]

    def validate(self, item: CappedConsumerLagWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedConsumerLagWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedConsumerLagWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_consumer_lag_window_validator() -> CappedConsumerLagWindowValidator:
    return CappedConsumerLagWindowValidator(
        rules=[CappedConsumerLagWindowCodeLengthRule(max_length=120), CappedConsumerLagWindowRatioRangeRule(min=9.0, max=3573.1), CappedConsumerLagWindowFeatureNameLengthRule(max_length=16), CappedConsumerLagWindowRequiredFeatureNameRule(message="capped consumer lag window needs a value"), CappedConsumerLagWindowCodePrefixRule(prefix="REF")],
    )


class CappedConsumerLagWindowStore(Protocol):
    """Keeps capped consumer lag windows by code."""

    def find(self, code: str) -> CappedConsumerLagWindow | None: ...

    def save(self, item: CappedConsumerLagWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedConsumerLagWindow]: ...


@dataclass
class MemoryCappedConsumerLagWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedConsumerLagWindow]
    order: list[str]

    def find(self, code: str) -> CappedConsumerLagWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedConsumerLagWindow) -> None:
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

    def list(self) -> list[CappedConsumerLagWindow]:
        out: list[CappedConsumerLagWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_consumer_lag_window_store() -> CappedConsumerLagWindowStore:
    return MemoryCappedConsumerLagWindowStore(items={}, order=[])


@dataclass
class CachedCappedConsumerLagWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedConsumerLagWindowStore
    entries: dict[str, CappedConsumerLagWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedConsumerLagWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedConsumerLagWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedConsumerLagWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedConsumerLagWindow]:
        return self.inner.list()


def new_cached_capped_consumer_lag_window_store(
    inner: MemoryCappedConsumerLagWindowStore,
    ttl: int,
    clock: Clock,
) -> CappedConsumerLagWindowStore:
    return CachedCappedConsumerLagWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedConsumerLagWindowQuery:
    """Selects capped consumer lag windows. Empty fields match all."""

    source: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedConsumerLagWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedConsumerLagWindow]) -> list[CappedConsumerLagWindow]:
        matched: list[CappedConsumerLagWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_consumer_lag_windows(
    store: CappedConsumerLagWindowStore,
    query: CappedConsumerLagWindowQuery,
) -> list[CappedConsumerLagWindow]:
    return query.apply(store.list())


def capped_consumer_lag_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def capped_consumer_lag_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_consumer_lag_window_code(code: str) -> str:
    """Puts a capped consumer lag window code in its canonical CCLW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCLW-"):
        return clean
    return f"CCLW-{clean.replace(' ', '-')}"
