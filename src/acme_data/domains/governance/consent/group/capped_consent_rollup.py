"""Capped consent rollups: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.rule.consent_summary import classify_consent_summary
from acme_data.domains.governance.consent.rule.global_consent_forecast import GlobalConsentForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class CappedConsentRollupStatus(StrEnum):
    """Where a capped consent rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedConsentRollup:
    """One capped consent rollup, with what the planners need to act on it."""

    code: str
    title: str
    summary: str
    attributes: dict[str, str]
    pinned: bool
    batch_size: int
    label: str
    status: CappedConsentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedConsentRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedConsentRollupStatus) -> bool:
        match self.status:
            case CappedConsentRollupStatus.DRAFT:
                return next_ == CappedConsentRollupStatus.CLOSED
            case CappedConsentRollupStatus.PENDING:
                match next_:
                    case CappedConsentRollupStatus.CLOSED:
                        return True
                return False
            case CappedConsentRollupStatus.ACTIVE:
                return next_ == CappedConsentRollupStatus.SUSPENDED
            case CappedConsentRollupStatus.SUSPENDED:
                match next_:
                    case CappedConsentRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedConsentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped consent rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped consent rollup'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> CappedConsentRollup:
        return CappedConsentRollup(
            code=self.code,
            title=self.title,
            summary=self.summary,
            attributes=self.attributes,
            pinned=self.pinned,
            batch_size=self.batch_size,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_consent_rollup(code: str, title: str) -> CappedConsentRollup:
    """Starts a capped consent rollup in status draft."""
    return CappedConsentRollup(
        code=code,
        title=title,
        summary="",
        attributes={},
        pinned=False,
        batch_size=0,
        label="",
        status=CappedConsentRollupStatus.DRAFT,
    )


class CappedConsentRollupStore(Protocol):
    """Keeps capped consent rollups by code."""

    def find(self, code: str) -> CappedConsentRollup | None: ...

    def save(self, item: CappedConsentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedConsentRollup]: ...


@dataclass
class MemoryCappedConsentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedConsentRollup]
    order: list[str]

    def find(self, code: str) -> CappedConsentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedConsentRollup) -> None:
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

    def list(self) -> list[CappedConsentRollup]:
        out: list[CappedConsentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_consent_rollup_store() -> CappedConsentRollupStore:
    return MemoryCappedConsentRollupStore(items={}, order=[])


@dataclass
class CachedCappedConsentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedConsentRollupStore
    entries: dict[str, CappedConsentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedConsentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedConsentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedConsentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedConsentRollup]:
        return self.inner.list()


def new_cached_capped_consent_rollup_store(
    inner: MemoryCappedConsentRollupStore,
    ttl: int,
    clock: Clock,
) -> CappedConsentRollupStore:
    return CachedCappedConsentRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedConsentRollupQuery:
    """Selects capped consent rollups. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedConsentRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedConsentRollup]) -> list[CappedConsentRollup]:
        matched: list[CappedConsentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_consent_rollups(
    store: CappedConsentRollupStore,
    query: CappedConsentRollupQuery,
) -> list[CappedConsentRollup]:
    return query.apply(store.list())


class CappedConsentRollupStep(Protocol):
    """One step of the capped consent rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedConsentRollup, value: float) -> float: ...


@dataclass
class CappedConsentRollupBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: CappedConsentRollup, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class FlaggedCappedConsentRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedConsentRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedConsentRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedConsentRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedConsentRollupEngine:
    """Runs the capped consent rollup steps in order and keeps a trace of each."""

    steps: list[CappedConsentRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedConsentRollup) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedConsentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_consent_rollup_engine(flags: Registry) -> CappedConsentRollupEngine:
    return CappedConsentRollupEngine(
        steps=[CappedConsentRollupBatchSizeOffsetAdjuster(weight=0.67), FlaggedCappedConsentRollupAdjuster(flags=flags, flag="capped-consent-rollup-default", percent=-9.1), MinimumCappedConsentRollupAdjuster(minimum=32.2)],
        trace=[],
        floor=5.0,
        ceiling=85283.0,
    )


def capped_consent_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_capped_consent_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_capped_consent_rollup(score: float) -> str:
    """Names the band a capped consent rollup score falls in."""
    if score < 11.2:
        return "critical"
    if score < 25.1:
        return "ok"
    if score < 41.8:
        return "elevated"
    return "minimal"


def summarize_global_consent_forecasts_for_rollup(items: list[GlobalConsentForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_capped_consent_rollups_from_forecast(items: list[GlobalConsentForecast]) -> list[CappedConsentRollup]:
    out: list[CappedConsentRollup] = []
    for item in items:
        derived = new_capped_consent_rollup(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_capped_consent_rollup(item: CappedConsentRollup) -> str:
    return classify_consent_summary(item.measured_value())
