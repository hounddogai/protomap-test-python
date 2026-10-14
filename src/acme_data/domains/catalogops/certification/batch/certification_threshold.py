"""Certification thresholds: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class CertificationThresholdStatus(StrEnum):
    """Where a certification threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CertificationThreshold:
    """A certification threshold as the certification team keeps it."""

    code: str
    name: str
    watermark: int
    country: str
    starts_at: int
    grace_days: int
    summary: str
    floor_value: float
    status: CertificationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CertificationThresholdStatus) -> bool:
        match self.status:
            case CertificationThresholdStatus.NEW:
                match next_:
                    case CertificationThresholdStatus.QUEUED | CertificationThresholdStatus.DONE:
                        return True
                return False
            case CertificationThresholdStatus.QUEUED:
                match next_:
                    case CertificationThresholdStatus.RUNNING | CertificationThresholdStatus.FAILED:
                        return True
                return False
            case CertificationThresholdStatus.RUNNING:
                return next_ == CertificationThresholdStatus.DONE or next_ == CertificationThresholdStatus.FAILED
            case CertificationThresholdStatus.DONE:
                match next_:
                    case CertificationThresholdStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(self.floor_value - float(self.watermark), 2)

    def copy(self) -> CertificationThreshold:
        return CertificationThreshold(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            country=self.country,
            starts_at=self.starts_at,
            grace_days=self.grace_days,
            summary=self.summary,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_certification_threshold(code: str, name: str) -> CertificationThreshold:
    """Starts a certification threshold in status new."""
    return CertificationThreshold(
        code=code,
        name=name,
        watermark=0,
        country="",
        starts_at=0,
        grace_days=0,
        summary="",
        floor_value=0.0,
        status=CertificationThresholdStatus.NEW,
    )


class CertificationThresholdRule(Protocol):
    """A rule a certification threshold must pass. Check returns its problems, or none."""

    def check(self, item: CertificationThreshold) -> list[str]: ...


@dataclass
class CertificationThresholdWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: CertificationThreshold) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class CertificationThresholdRequiredCountryRule:
    message: str

    def check(self, item: CertificationThreshold) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationThresholdRequiredNameRule:
    message: str

    def check(self, item: CertificationThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationThresholdCodePrefixRule:
    prefix: str

    def check(self, item: CertificationThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationThresholdRequiredCodeRule:
    message: str

    def check(self, item: CertificationThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationThresholdFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CertificationThreshold) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationThresholdValidator:
    """Runs every rule of a certification threshold."""

    rules: list[CertificationThresholdRule]

    def validate(self, item: CertificationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_threshold_validator() -> CertificationThresholdValidator:
    return CertificationThresholdValidator(
        rules=[CertificationThresholdWatermarkRangeRule(min=80, max=255), CertificationThresholdRequiredCountryRule(message="certification threshold needs an entry"), CertificationThresholdRequiredNameRule(message="certification threshold needs a value"), CertificationThresholdCodePrefixRule(prefix="Q"), CertificationThresholdRequiredCodeRule(message="certification threshold needs a value"), CertificationThresholdFloorValueRangeRule(min=9.3, max=1840.5)],
    )


class CertificationThresholdStore(Protocol):
    """Keeps certification thresholds by code."""

    def find(self, code: str) -> CertificationThreshold | None: ...

    def save(self, item: CertificationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationThreshold]: ...


@dataclass
class MemoryCertificationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationThreshold]
    order: list[str]

    def find(self, code: str) -> CertificationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationThreshold) -> None:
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

    def list(self) -> list[CertificationThreshold]:
        out: list[CertificationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_threshold_store() -> CertificationThresholdStore:
    return MemoryCertificationThresholdStore(items={}, order=[])


@dataclass
class CachedCertificationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationThresholdStore
    entries: dict[str, CertificationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationThreshold]:
        return self.inner.list()


def new_cached_certification_threshold_store(
    inner: MemoryCertificationThresholdStore,
    ttl: int,
    clock: Clock,
) -> CertificationThresholdStore:
    return CachedCertificationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationThresholdQuery:
    """Selects certification thresholds. Empty fields match all."""

    country: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationThreshold) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationThreshold]) -> list[CertificationThreshold]:
        matched: list[CertificationThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_thresholds(
    store: CertificationThresholdStore,
    query: CertificationThresholdQuery,
) -> list[CertificationThreshold]:
    return query.apply(store.list())


@dataclass
class CertificationThresholdView:
    """How screens and exports show a certification threshold."""

    code: str
    name: str
    watermark: str
    country: str
    starts_at: str
    grace_days: str
    summary: str
    floor_value: str
    status_label: str


def to_certification_threshold_view(item: CertificationThreshold) -> CertificationThresholdView:
    return CertificationThresholdView(
        code=item.code,
        name=item.name,
        watermark=str(item.watermark),
        country=item.country,
        starts_at=str(item.starts_at),
        grace_days=str(item.grace_days),
        summary=item.summary,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_certification_threshold_views(items: list[CertificationThreshold]) -> list[CertificationThresholdView]:
    views: list[CertificationThresholdView] = []
    for item in items:
        views.append(to_certification_threshold_view(item))
    return views


def sum_certification_threshold_view(view: CertificationThresholdView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_starts_at = int(view.starts_at)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_watermark) + float(parsed_starts_at) + float(parsed_grace_days)


def certification_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72695.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72695.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_certification_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
