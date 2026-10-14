"""Steward thresholds: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.reservation.certification_manifest import (
    certification_manifest_weight,
)
from acme_data.domains.catalogops.certification.reservation.certification_window import CertificationWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StewardThresholdStatus(StrEnum):
    """Where a steward threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StewardThreshold:
    """One steward threshold, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    checksum: str
    schema_version: int
    segment: str
    quantity: int
    version: int
    unit: str
    status: StewardThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StewardThresholdStatus) -> bool:
        match self.status:
            case StewardThresholdStatus.REQUESTED:
                match next_:
                    case StewardThresholdStatus.GRANTED | StewardThresholdStatus.REVOKED:
                        return True
                return False
            case StewardThresholdStatus.GRANTED:
                match next_:
                    case StewardThresholdStatus.REVOKED | StewardThresholdStatus.EXPIRED:
                        return True
                return False
            case StewardThresholdStatus.REVOKED:
                return next_ == StewardThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: StewardThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(float(self.quantity) * float(self.version), 2)

    def copy(self) -> StewardThreshold:
        return StewardThreshold(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            checksum=self.checksum,
            schema_version=self.schema_version,
            segment=self.segment,
            quantity=self.quantity,
            version=self.version,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_steward_threshold(code: str, name: str) -> StewardThreshold:
    """Starts a steward threshold in status requested."""
    return StewardThreshold(
        code=code,
        name=name,
        sample_rate=0.0,
        checksum="",
        schema_version=0,
        segment="",
        quantity=0,
        version=0,
        unit="",
        status=StewardThresholdStatus.REQUESTED,
    )


class StewardThresholdRule(Protocol):
    """A rule a steward threshold must pass. Check returns its problems, or none."""

    def check(self, item: StewardThreshold) -> list[str]: ...


@dataclass
class StewardThresholdRequiredChecksumRule:
    message: str

    def check(self, item: StewardThreshold) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StewardThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class StewardThresholdVersionRangeRule:
    min: int
    max: int

    def check(self, item: StewardThreshold) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class StewardThresholdValidator:
    """Runs every rule of a steward threshold."""

    rules: list[StewardThresholdRule]

    def validate(self, item: StewardThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_threshold_validator() -> StewardThresholdValidator:
    return StewardThresholdValidator(
        rules=[StewardThresholdRequiredChecksumRule(message="steward threshold needs a value"), StewardThresholdAllowedCodeRule(allowed=[]), StewardThresholdVersionRangeRule(min=3600, max=86400)],
    )


class StewardThresholdStore(Protocol):
    """Keeps steward thresholds by code."""

    def find(self, code: str) -> StewardThreshold | None: ...

    def save(self, item: StewardThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardThreshold]: ...


@dataclass
class MemoryStewardThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardThreshold]
    order: list[str]

    def find(self, code: str) -> StewardThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardThreshold) -> None:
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

    def list(self) -> list[StewardThreshold]:
        out: list[StewardThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_threshold_store() -> StewardThresholdStore:
    return MemoryStewardThresholdStore(items={}, order=[])


@dataclass
class CachedStewardThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardThresholdStore
    entries: dict[str, StewardThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardThreshold]:
        return self.inner.list()


def new_cached_steward_threshold_store(
    inner: MemoryStewardThresholdStore,
    ttl: int,
    clock: Clock,
) -> StewardThresholdStore:
    return CachedStewardThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardThresholdQuery:
    """Selects steward thresholds. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardThreshold]) -> list[StewardThreshold]:
        matched: list[StewardThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_thresholds(store: StewardThresholdStore, query: StewardThresholdQuery) -> list[StewardThreshold]:
    return query.apply(store.list())


@dataclass
class StewardThresholdView:
    """How screens and exports show a steward threshold."""

    code: str
    name: str
    sample_rate: str
    checksum: str
    schema_version: str
    segment_text: str
    quantity: str
    version_text: str
    unit_text: str
    status_label: str


def to_steward_threshold_view(item: StewardThreshold) -> StewardThresholdView:
    return StewardThresholdView(
        code=item.code,
        name=truncate(item.name, 64),
        sample_rate=format(item.sample_rate, ".2f"),
        checksum=truncate(item.checksum, 40),
        schema_version=str(item.schema_version),
        segment_text=truncate(item.segment, 80),
        quantity=str(item.quantity),
        version_text=str(item.version),
        unit_text=truncate(item.unit, 64),
        status_label=f"{item.status}".upper(),
    )


def to_steward_threshold_views(items: list[StewardThreshold]) -> list[StewardThresholdView]:
    views: list[StewardThresholdView] = []
    for item in items:
        views.append(to_steward_threshold_view(item))
    return views


def sum_steward_threshold_view(view: StewardThresholdView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_schema_version = int(view.schema_version)
    parsed_quantity = int(view.quantity)
    return parsed_sample_rate + float(parsed_schema_version) + float(parsed_quantity)


def steward_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def steward_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35169.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35169.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_steward_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def steward_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_certification_windows_for_threshold(items: list[CertificationWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_steward_thresholds_from_window(items: list[CertificationWindow]) -> list[StewardThreshold]:
    out: list[StewardThreshold] = []
    for item in items:
        derived = new_steward_threshold(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_steward_threshold(item: StewardThreshold) -> float:
    return certification_manifest_weight(7, True)
