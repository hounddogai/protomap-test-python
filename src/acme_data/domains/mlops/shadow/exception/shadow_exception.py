"""Shadow exceptions: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.notice.feature_view_audit import FeatureViewAudit
from acme_data.domains.mlops.feature_view.notice.feature_view_notice import classify_feature_view_notice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ShadowExceptionStatus(StrEnum):
    """Where a shadow exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ShadowException:
    """A shadow exception. Its code is unique within a tenant."""

    code: str
    label: str
    rate: float
    sample_rate: float
    owner_id: str
    channel: str
    status: ShadowExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ShadowExceptionStatus) -> bool:
        match self.status:
            case ShadowExceptionStatus.DRAFT:
                match next_:
                    case ShadowExceptionStatus.ACTIVE | ShadowExceptionStatus.SUSPENDED:
                        return True
                return False
            case ShadowExceptionStatus.PENDING:
                return next_ == ShadowExceptionStatus.SUSPENDED or next_ == ShadowExceptionStatus.CLOSED
            case ShadowExceptionStatus.ACTIVE:
                match next_:
                    case ShadowExceptionStatus.SUSPENDED:
                        return True
                return False
            case ShadowExceptionStatus.SUSPENDED:
                return next_ == ShadowExceptionStatus.CLOSED
        return False

    def move_to(self, next_: ShadowExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(self.rate + self.sample_rate, 2)

    def copy(self) -> ShadowException:
        return ShadowException(
            code=self.code,
            label=self.label,
            rate=self.rate,
            sample_rate=self.sample_rate,
            owner_id=self.owner_id,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_shadow_exception(code: str, label: str) -> ShadowException:
    """Starts a shadow exception in status draft."""
    return ShadowException(
        code=code,
        label=label,
        rate=0.0,
        sample_rate=0.0,
        owner_id="",
        channel="",
        status=ShadowExceptionStatus.DRAFT,
    )


class ShadowExceptionStore(Protocol):
    """Keeps shadow exceptions by code."""

    def find(self, code: str) -> ShadowException | None: ...

    def save(self, item: ShadowException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowException]: ...


@dataclass
class MemoryShadowExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowException]
    order: list[str]

    def find(self, code: str) -> ShadowException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowException) -> None:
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

    def list(self) -> list[ShadowException]:
        out: list[ShadowException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_exception_store() -> ShadowExceptionStore:
    return MemoryShadowExceptionStore(items={}, order=[])


@dataclass
class CachedShadowExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowExceptionStore
    entries: dict[str, ShadowException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowException]:
        return self.inner.list()


def new_cached_shadow_exception_store(
    inner: MemoryShadowExceptionStore,
    ttl: int,
    clock: Clock,
) -> ShadowExceptionStore:
    return CachedShadowExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowExceptionQuery:
    """Selects shadow exceptions. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowException) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowException]) -> list[ShadowException]:
        matched: list[ShadowException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_exceptions(store: ShadowExceptionStore, query: ShadowExceptionQuery) -> list[ShadowException]:
    return query.apply(store.list())


class ShadowExceptionModifier(Protocol):
    """One step of the shadow exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowException, value: float) -> float: ...


@dataclass
class TieredShadowExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingShadowExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ShadowExceptionSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ShadowException, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CapShadowExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ShadowExceptionEngine:
    """Runs the shadow exception steps in order and keeps a trace of each."""

    steps: list[ShadowExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ShadowException) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_shadow_exception_engine() -> ShadowExceptionEngine:
    return ShadowExceptionEngine(
        steps=[TieredShadowExceptionAdjuster(bounds=[4565.0, 6853.0, 8839.0], rates=[1.19, 0.95, 0.9]), RoundingShadowExceptionAdjuster(step=1.0), ShadowExceptionSampleRateOffsetAdjuster(weight=0.83), CapShadowExceptionAdjuster(cap=39918.0)],
        trace=[],
        floor=1.6,
        ceiling=51253.9,
    )


def merge_shadow_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_shadow_exception_code(code: str) -> str:
    """Puts a shadow exception code in its canonical SE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SE-"):
        return clean
    return f"SE-{clean.replace(' ', '-')}"


def summarize_feature_view_audits_for_exception(items: list[FeatureViewAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_shadow_exceptions_from_audit(items: list[FeatureViewAudit]) -> list[ShadowException]:
    out: list[ShadowException] = []
    for item in items:
        derived = new_shadow_exception(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_shadow_exception(item: ShadowException) -> str:
    return classify_feature_view_notice(item.weighted_value())
