"""Cursor quotas: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.bundle.cursor_rule import classify_cursor_rule
from acme_data.domains.ingestion.cursor.bundle.strict_cursor_variance import StrictCursorVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CursorQuotaStatus(StrEnum):
    """Where a cursor quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CursorQuota:
    """One cursor quota, with what the planners need to act on it."""

    code: str
    title: str
    bytes_scanned: int
    column: str
    freshness_hours: int
    summary: str
    margin: float
    archived: bool
    status: CursorQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CursorQuotaStatus) -> bool:
        match self.status:
            case CursorQuotaStatus.NEW:
                return next_ == CursorQuotaStatus.RUNNING
            case CursorQuotaStatus.QUEUED:
                return next_ == CursorQuotaStatus.DONE or next_ == CursorQuotaStatus.FAILED
            case CursorQuotaStatus.RUNNING:
                match next_:
                    case CursorQuotaStatus.DONE | CursorQuotaStatus.FAILED:
                        return True
                return False
            case CursorQuotaStatus.DONE:
                match next_:
                    case CursorQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(self.margin * float(self.freshness_hours), 2)

    def copy(self) -> CursorQuota:
        return CursorQuota(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            column=self.column,
            freshness_hours=self.freshness_hours,
            summary=self.summary,
            margin=self.margin,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cursor_quota(code: str, title: str) -> CursorQuota:
    """Starts a cursor quota in status new."""
    return CursorQuota(
        code=code,
        title=title,
        bytes_scanned=0,
        column="",
        freshness_hours=0,
        summary="",
        margin=0.0,
        archived=False,
        status=CursorQuotaStatus.NEW,
    )


class CursorQuotaRule(Protocol):
    """A rule a cursor quota must pass. Check returns its problems, or none."""

    def check(self, item: CursorQuota) -> list[str]: ...


@dataclass
class CursorQuotaRequiredCodeRule:
    message: str

    def check(self, item: CursorQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorQuotaCodeLengthRule:
    max_length: int

    def check(self, item: CursorQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorQuotaCodePrefixRule:
    prefix: str

    def check(self, item: CursorQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorQuotaTitleLengthRule:
    max_length: int

    def check(self, item: CursorQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorQuotaValidator:
    """Runs every rule of a cursor quota."""

    rules: list[CursorQuotaRule]

    def validate(self, item: CursorQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_quota_validator() -> CursorQuotaValidator:
    return CursorQuotaValidator(
        rules=[CursorQuotaRequiredCodeRule(message="cursor quota needs a value"), CursorQuotaCodeLengthRule(max_length=3600), CursorQuotaCodePrefixRule(prefix="REF"), CursorQuotaTitleLengthRule(max_length=80)],
    )


class CursorQuotaStore(Protocol):
    """Keeps cursor quotas by code."""

    def find(self, code: str) -> CursorQuota | None: ...

    def save(self, item: CursorQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorQuota]: ...


@dataclass
class MemoryCursorQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorQuota]
    order: list[str]

    def find(self, code: str) -> CursorQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorQuota) -> None:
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

    def list(self) -> list[CursorQuota]:
        out: list[CursorQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_quota_store() -> CursorQuotaStore:
    return MemoryCursorQuotaStore(items={}, order=[])


@dataclass
class CachedCursorQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorQuotaStore
    entries: dict[str, CursorQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorQuota]:
        return self.inner.list()


def new_cached_cursor_quota_store(inner: MemoryCursorQuotaStore, ttl: int, clock: Clock) -> CursorQuotaStore:
    return CachedCursorQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorQuotaQuery:
    """Selects cursor quotas. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorQuota]) -> list[CursorQuota]:
        matched: list[CursorQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_quotas(store: CursorQuotaStore, query: CursorQuotaQuery) -> list[CursorQuota]:
    return query.apply(store.list())


class CursorQuotaStep(Protocol):
    """One step of the cursor quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorQuota, value: float) -> float: ...


@dataclass
class RoundingCursorQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CursorQuotaBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: CursorQuota, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CapCursorQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCursorQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleCursorQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CursorQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCursorQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorQuotaEngine:
    """Runs the cursor quota steps in order and keeps a trace of each."""

    steps: list[CursorQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CursorQuota) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[CursorQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cursor_quota_engine() -> CursorQuotaEngine:
    return CursorQuotaEngine(
        steps=[RoundingCursorQuotaAdjuster(step=0.25), CursorQuotaBytesScannedOffsetAdjuster(weight=1.16), CapCursorQuotaAdjuster(cap=39211.0), TieredCursorQuotaAdjuster(bounds=[5141.0, 8655.0], rates=[1.14, 0.91]), TitleCursorQuotaAdjuster(factors={"west": 0.9}), PercentCursorQuotaAdjuster(percent=-7.1)],
        trace=[],
        floor=0.5,
        ceiling=61536.7,
    )


def cursor_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58523.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58523.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_cursor_quota_code(code: str) -> str:
    """Puts a cursor quota code in its canonical CQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CQ-"):
        return clean
    return f"CQ-{clean.replace(' ', '-')}"


def cursor_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_cursor_quota(score: float) -> str:
    """Names the band a cursor quota score falls in."""
    if score < 21.0:
        return "medium"
    if score < 61.6:
        return "minimal"
    if score < 76.6:
        return "ok"
    return "watch"


def summarize_strict_cursor_variances_for_quota(items: list[StrictCursorVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_cursor_quotas_from_variance(items: list[StrictCursorVariance]) -> list[CursorQuota]:
    out: list[CursorQuota] = []
    for item in items:
        derived = new_cursor_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_cursor_quota(item: CursorQuota) -> str:
    return classify_cursor_rule(item.weighted_total())
