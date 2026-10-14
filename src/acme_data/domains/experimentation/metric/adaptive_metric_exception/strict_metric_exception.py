"""Strict metric exceptions: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.metric_override.manual_metric_summary import ManualMetricSummary
from acme_data.domains.experimentation.metric.metric_override.regional_metric_forecast import (
    normalize_regional_metric_forecast_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class StrictMetricExceptionStatus(StrEnum):
    """Where a strict metric exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictMetricException:
    """The record of a strict metric exception and its current status."""

    code: str
    name: str
    contact_email: str
    grace_days: int
    external_ref: str
    attributes: dict[str, str]
    batch_size: int
    margin: float
    approved: bool
    expires_at: int
    checksum: str
    status: StrictMetricExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMetricExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictMetricExceptionStatus) -> bool:
        match self.status:
            case StrictMetricExceptionStatus.NEW:
                return next_ == StrictMetricExceptionStatus.FAILED
            case StrictMetricExceptionStatus.QUEUED:
                return next_ == StrictMetricExceptionStatus.RUNNING or next_ == StrictMetricExceptionStatus.FAILED
            case StrictMetricExceptionStatus.RUNNING:
                return next_ == StrictMetricExceptionStatus.DONE or next_ == StrictMetricExceptionStatus.FAILED
            case StrictMetricExceptionStatus.DONE:
                match next_:
                    case StrictMetricExceptionStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictMetricExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict metric exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'strict metric exception'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(float(self.batch_size) + self.margin, 2)

    def copy(self) -> StrictMetricException:
        return StrictMetricException(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            grace_days=self.grace_days,
            external_ref=self.external_ref,
            attributes=self.attributes,
            batch_size=self.batch_size,
            margin=self.margin,
            approved=self.approved,
            expires_at=self.expires_at,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_metric_exception(code: str, name: str) -> StrictMetricException:
    """Starts a strict metric exception in status new."""
    return StrictMetricException(
        code=code,
        name=name,
        contact_email="",
        grace_days=0,
        external_ref="",
        attributes={},
        batch_size=0,
        margin=0.0,
        approved=False,
        expires_at=0,
        checksum="",
        status=StrictMetricExceptionStatus.NEW,
    )


class StrictMetricExceptionRule(Protocol):
    """A rule a strict metric exception must pass. Check returns its problems, or none."""

    def check(self, item: StrictMetricException) -> list[str]: ...


@dataclass
class StrictMetricExceptionBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: StrictMetricException) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictMetricExceptionExternalRefLengthRule:
    max_length: int

    def check(self, item: StrictMetricException) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMetricExceptionCodePrefixRule:
    prefix: str

    def check(self, item: StrictMetricException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictMetricExceptionNameLengthRule:
    max_length: int

    def check(self, item: StrictMetricException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMetricExceptionAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: StrictMetricException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is too long"]
        return []


@dataclass
class StrictMetricExceptionValidator:
    """Runs every rule of a strict metric exception."""

    rules: list[StrictMetricExceptionRule]

    def validate(self, item: StrictMetricException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictMetricException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMetricException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_metric_exception_validator() -> StrictMetricExceptionValidator:
    return StrictMetricExceptionValidator(
        rules=[StrictMetricExceptionBatchSizeRangeRule(min=16, max=64), StrictMetricExceptionExternalRefLengthRule(max_length=64), StrictMetricExceptionCodePrefixRule(prefix="X"), StrictMetricExceptionNameLengthRule(max_length=16), StrictMetricExceptionAllowedChecksumRule(allowed=["default"])],
    )


class StrictMetricExceptionStore(Protocol):
    """Keeps strict metric exceptions by code."""

    def find(self, code: str) -> StrictMetricException | None: ...

    def save(self, item: StrictMetricException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMetricException]: ...


@dataclass
class MemoryStrictMetricExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMetricException]
    order: list[str]

    def find(self, code: str) -> StrictMetricException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMetricException) -> None:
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

    def list(self) -> list[StrictMetricException]:
        out: list[StrictMetricException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_metric_exception_store() -> StrictMetricExceptionStore:
    return MemoryStrictMetricExceptionStore(items={}, order=[])


@dataclass
class CachedStrictMetricExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMetricExceptionStore
    entries: dict[str, StrictMetricException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMetricException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMetricException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMetricException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMetricException]:
        return self.inner.list()


def new_cached_strict_metric_exception_store(
    inner: MemoryStrictMetricExceptionStore,
    ttl: int,
    clock: Clock,
) -> StrictMetricExceptionStore:
    return CachedStrictMetricExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMetricExceptionQuery:
    """Selects strict metric exceptions. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMetricException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMetricException]) -> list[StrictMetricException]:
        matched: list[StrictMetricException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_metric_exceptions(
    store: StrictMetricExceptionStore,
    query: StrictMetricExceptionQuery,
) -> list[StrictMetricException]:
    return query.apply(store.list())


@dataclass
class StrictMetricExceptionView:
    """How screens and exports show a strict metric exception."""

    code_text: str
    name: str
    contact_email: str
    grace_days: str
    external_ref: str
    batch_size: str
    margin: str
    approved_text: str
    expires_at: str
    checksum: str
    status_label: str


def to_strict_metric_exception_view(item: StrictMetricException) -> StrictMetricExceptionView:
    return StrictMetricExceptionView(
        code_text=item.code,
        name=item.name,
        contact_email=truncate(item.contact_email, 120),
        grace_days=str(item.grace_days),
        external_ref=item.external_ref,
        batch_size=str(item.batch_size),
        margin=format(item.margin, ".2f"),
        approved_text=f"{item.approved}",
        expires_at=str(item.expires_at),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_strict_metric_exception_views(items: list[StrictMetricException]) -> list[StrictMetricExceptionView]:
    views: list[StrictMetricExceptionView] = []
    for item in items:
        views.append(to_strict_metric_exception_view(item))
    return views


def sum_strict_metric_exception_view(view: StrictMetricExceptionView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_batch_size = int(view.batch_size)
    parsed_margin = float(view.margin)
    return float(parsed_grace_days) + float(parsed_batch_size) + parsed_margin


def strict_metric_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_metric_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_manual_metric_summaries_for_exception(items: list[ManualMetricSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_strict_metric_exceptions_from_summary(items: list[ManualMetricSummary]) -> list[StrictMetricException]:
    out: list[StrictMetricException] = []
    for item in items:
        derived = new_strict_metric_exception(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_strict_metric_exception(item: StrictMetricException) -> str:
    return normalize_regional_metric_forecast_code(item.code)
