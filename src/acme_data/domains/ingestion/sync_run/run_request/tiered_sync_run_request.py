"""Tiered sync run requests: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class TieredSyncRunRequestStatus(StrEnum):
    """Where a tiered sync run request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredSyncRunRequest:
    """A tiered sync run request as the sync run team keeps it."""

    code: str
    label: str
    attributes: dict[str, str]
    amount: float
    summary: str
    drift: float
    expires_at: int
    status: TieredSyncRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSyncRunRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredSyncRunRequestStatus) -> bool:
        match self.status:
            case TieredSyncRunRequestStatus.OPEN:
                return next_ == TieredSyncRunRequestStatus.IN_REVIEW or next_ == TieredSyncRunRequestStatus.REOPENED
            case TieredSyncRunRequestStatus.IN_REVIEW:
                match next_:
                    case TieredSyncRunRequestStatus.REOPENED | TieredSyncRunRequestStatus.ARCHIVED:
                        return True
                return False
            case TieredSyncRunRequestStatus.RESOLVED:
                return next_ == TieredSyncRunRequestStatus.REOPENED or next_ == TieredSyncRunRequestStatus.ARCHIVED
            case TieredSyncRunRequestStatus.REOPENED:
                match next_:
                    case TieredSyncRunRequestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredSyncRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered sync run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.drift * float(self.expires_at), 2)

    def copy(self) -> TieredSyncRunRequest:
        return TieredSyncRunRequest(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            amount=self.amount,
            summary=self.summary,
            drift=self.drift,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_sync_run_request(code: str, label: str) -> TieredSyncRunRequest:
    """Starts a tiered sync run request in status open."""
    return TieredSyncRunRequest(
        code=code,
        label=label,
        attributes={},
        amount=0.0,
        summary="",
        drift=0.0,
        expires_at=0,
        status=TieredSyncRunRequestStatus.OPEN,
    )


class TieredSyncRunRequestRule(Protocol):
    """A rule a tiered sync run request must pass. Check returns its problems, or none."""

    def check(self, item: TieredSyncRunRequest) -> list[str]: ...


@dataclass
class TieredSyncRunRequestAmountRangeRule:
    min: float
    max: float

    def check(self, item: TieredSyncRunRequest) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSyncRunRequestAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: TieredSyncRunRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is not allowed"]
        return []


@dataclass
class TieredSyncRunRequestCodePrefixRule:
    prefix: str

    def check(self, item: TieredSyncRunRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredSyncRunRequestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredSyncRunRequest) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class TieredSyncRunRequestCodeLengthRule:
    max_length: int

    def check(self, item: TieredSyncRunRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSyncRunRequestDriftRangeRule:
    min: float
    max: float

    def check(self, item: TieredSyncRunRequest) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSyncRunRequestValidator:
    """Runs every rule of a tiered sync run request."""

    rules: list[TieredSyncRunRequestRule]

    def validate(self, item: TieredSyncRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredSyncRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSyncRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_sync_run_request_validator() -> TieredSyncRunRequestValidator:
    return TieredSyncRunRequestValidator(
        rules=[TieredSyncRunRequestAmountRangeRule(min=9.5, max=1134.6), TieredSyncRunRequestAllowedSummaryRule(allowed=["weighted"]), TieredSyncRunRequestCodePrefixRule(prefix="Q"), TieredSyncRunRequestExpiresAtRangeRule(min=120, max=255), TieredSyncRunRequestCodeLengthRule(max_length=32), TieredSyncRunRequestDriftRangeRule(min=9.2, max=4774.9)],
    )


class TieredSyncRunRequestStore(Protocol):
    """Keeps tiered sync run requests by code."""

    def find(self, code: str) -> TieredSyncRunRequest | None: ...

    def save(self, item: TieredSyncRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSyncRunRequest]: ...


@dataclass
class MemoryTieredSyncRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSyncRunRequest]
    order: list[str]

    def find(self, code: str) -> TieredSyncRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSyncRunRequest) -> None:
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

    def list(self) -> list[TieredSyncRunRequest]:
        out: list[TieredSyncRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_sync_run_request_store() -> TieredSyncRunRequestStore:
    return MemoryTieredSyncRunRequestStore(items={}, order=[])


@dataclass
class CachedTieredSyncRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSyncRunRequestStore
    entries: dict[str, TieredSyncRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSyncRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSyncRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSyncRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSyncRunRequest]:
        return self.inner.list()


def new_cached_tiered_sync_run_request_store(
    inner: MemoryTieredSyncRunRequestStore,
    ttl: int,
    clock: Clock,
) -> TieredSyncRunRequestStore:
    return CachedTieredSyncRunRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredSyncRunRequestQuery:
    """Selects tiered sync run requests. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSyncRunRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSyncRunRequest]) -> list[TieredSyncRunRequest]:
        matched: list[TieredSyncRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_sync_run_requests(
    store: TieredSyncRunRequestStore,
    query: TieredSyncRunRequestQuery,
) -> list[TieredSyncRunRequest]:
    return query.apply(store.list())


class TieredSyncRunRequestFactor(Protocol):
    """One step of the tiered sync run request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredSyncRunRequest, value: float) -> float: ...


@dataclass
class LabelTieredSyncRunRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredSyncRunRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTieredSyncRunRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredSyncRunRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredSyncRunRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredSyncRunRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSyncRunRequestExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: TieredSyncRunRequest, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class FlaggedTieredSyncRunRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredSyncRunRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSyncRunRequestEngine:
    """Runs the tiered sync run request steps in order and keeps a trace of each."""

    steps: list[TieredSyncRunRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredSyncRunRequest) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[TieredSyncRunRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_sync_run_request_engine(flags: Registry) -> TieredSyncRunRequestEngine:
    return TieredSyncRunRequestEngine(
        steps=[LabelTieredSyncRunRequestAdjuster(factors={"online": 1.28, "east": 0.88, "central": 0.84}), TieredTieredSyncRunRequestAdjuster(bounds=[3109.0, 3739.0, 3781.0], rates=[0.9, 1.17, 0.95]), CapTieredSyncRunRequestAdjuster(cap=8035.0), TieredSyncRunRequestExpiresAtOffsetAdjuster(weight=0.06), FlaggedTieredSyncRunRequestAdjuster(flags=flags, flag="tiered-sync-run-request-primary", percent=1.5)],
        trace=[],
        floor=4.5,
        ceiling=69002.6,
    )


def classify_tiered_sync_run_request(score: float) -> str:
    """Names the band a tiered sync run request score falls in."""
    if score < 11.5:
        return "high"
    if score < 63.6:
        return "low"
    return "critical"


def normalize_tiered_sync_run_request_code(code: str) -> str:
    """Puts a tiered sync run request code in its canonical TSRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSRR-"):
        return clean
    return f"TSRR-{clean.replace(' ', '-')}"
