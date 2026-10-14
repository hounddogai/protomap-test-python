"""Fallback parameter quotas: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackParameterQuotaStatus(StrEnum):
    """Where a fallback parameter quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackParameterQuota:
    """One fallback parameter quota, with what the planners need to act on it."""

    code: str
    name: str
    description: str
    score: float
    amount: float
    source: str
    expires_at: int
    country: str
    pinned: bool
    sample_rate: float
    status: FallbackParameterQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackParameterQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackParameterQuotaStatus) -> bool:
        match self.status:
            case FallbackParameterQuotaStatus.NEW:
                return next_ == FallbackParameterQuotaStatus.QUEUED or next_ == FallbackParameterQuotaStatus.FAILED
            case FallbackParameterQuotaStatus.QUEUED:
                match next_:
                    case FallbackParameterQuotaStatus.DONE:
                        return True
                return False
            case FallbackParameterQuotaStatus.RUNNING:
                match next_:
                    case FallbackParameterQuotaStatus.DONE:
                        return True
                return False
            case FallbackParameterQuotaStatus.DONE:
                match next_:
                    case FallbackParameterQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackParameterQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback parameter quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(self.score - self.amount, 2)

    def copy(self) -> FallbackParameterQuota:
        return FallbackParameterQuota(
            code=self.code,
            name=self.name,
            description=self.description,
            score=self.score,
            amount=self.amount,
            source=self.source,
            expires_at=self.expires_at,
            country=self.country,
            pinned=self.pinned,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_parameter_quota(code: str, name: str) -> FallbackParameterQuota:
    """Starts a fallback parameter quota in status new."""
    return FallbackParameterQuota(
        code=code,
        name=name,
        description="",
        score=0.0,
        amount=0.0,
        source="",
        expires_at=0,
        country="",
        pinned=False,
        sample_rate=0.0,
        status=FallbackParameterQuotaStatus.NEW,
    )


class FallbackParameterQuotaRule(Protocol):
    """A rule a fallback parameter quota must pass. Check returns its problems, or none."""

    def check(self, item: FallbackParameterQuota) -> list[str]: ...


@dataclass
class FallbackParameterQuotaScoreRangeRule:
    min: float
    max: float

    def check(self, item: FallbackParameterQuota) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackParameterQuotaNameLengthRule:
    max_length: int

    def check(self, item: FallbackParameterQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackParameterQuotaAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: FallbackParameterQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is too long"]
        return []


@dataclass
class FallbackParameterQuotaSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: FallbackParameterQuota) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class FallbackParameterQuotaValidator:
    """Runs every rule of a fallback parameter quota."""

    rules: list[FallbackParameterQuotaRule]

    def validate(self, item: FallbackParameterQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackParameterQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackParameterQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_parameter_quota_validator() -> FallbackParameterQuotaValidator:
    return FallbackParameterQuotaValidator(
        rules=[FallbackParameterQuotaScoreRangeRule(min=6.1, max=346.3), FallbackParameterQuotaNameLengthRule(max_length=16), FallbackParameterQuotaAllowedDescriptionRule(allowed=["pending"]), FallbackParameterQuotaSampleRateRangeRule(min=2.1, max=1715.7)],
    )


class FallbackParameterQuotaStore(Protocol):
    """Keeps fallback parameter quotas by code."""

    def find(self, code: str) -> FallbackParameterQuota | None: ...

    def save(self, item: FallbackParameterQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackParameterQuota]: ...


@dataclass
class MemoryFallbackParameterQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackParameterQuota]
    order: list[str]

    def find(self, code: str) -> FallbackParameterQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackParameterQuota) -> None:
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

    def list(self) -> list[FallbackParameterQuota]:
        out: list[FallbackParameterQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_parameter_quota_store() -> FallbackParameterQuotaStore:
    return MemoryFallbackParameterQuotaStore(items={}, order=[])


@dataclass
class CachedFallbackParameterQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackParameterQuotaStore
    entries: dict[str, FallbackParameterQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackParameterQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackParameterQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackParameterQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackParameterQuota]:
        return self.inner.list()


def new_cached_fallback_parameter_quota_store(
    inner: MemoryFallbackParameterQuotaStore,
    ttl: int,
    clock: Clock,
) -> FallbackParameterQuotaStore:
    return CachedFallbackParameterQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackParameterQuotaQuery:
    """Selects fallback parameter quotas. Empty fields match all."""

    source: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackParameterQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackParameterQuota]) -> list[FallbackParameterQuota]:
        matched: list[FallbackParameterQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_parameter_quotas(
    store: FallbackParameterQuotaStore,
    query: FallbackParameterQuotaQuery,
) -> list[FallbackParameterQuota]:
    return query.apply(store.list())


class FallbackParameterQuotaModifier(Protocol):
    """One step of the fallback parameter quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackParameterQuota, value: float) -> float: ...


@dataclass
class RoundingFallbackParameterQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackParameterQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourceFallbackParameterQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: FallbackParameterQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackParameterQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackParameterQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFallbackParameterQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackParameterQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackParameterQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackParameterQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackParameterQuotaEngine:
    """Runs the fallback parameter quota steps in order and keeps a trace of each."""

    steps: list[FallbackParameterQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackParameterQuota) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackParameterQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_parameter_quota_engine(flags: Registry) -> FallbackParameterQuotaEngine:
    return FallbackParameterQuotaEngine(
        steps=[RoundingFallbackParameterQuotaAdjuster(step=0.5), SourceFallbackParameterQuotaAdjuster(factors={"south": 0.89, "online": 0.89, "west": 0.83}), PercentFallbackParameterQuotaAdjuster(percent=4.1), FlaggedFallbackParameterQuotaAdjuster(flags=flags, flag="fallback-parameter-quota-seasonal", percent=7.9), CapFallbackParameterQuotaAdjuster(cap=984.0)],
        trace=[],
        floor=0.9,
        ceiling=1170.8,
    )


@dataclass
class FallbackParameterQuotaView:
    """How screens and exports show a fallback parameter quota."""

    code_text: str
    name: str
    description: str
    score: str
    amount_text: str
    source: str
    expires_at: str
    country: str
    pinned_text: str
    sample_rate: str
    status_label: str


def to_fallback_parameter_quota_view(item: FallbackParameterQuota) -> FallbackParameterQuotaView:
    return FallbackParameterQuotaView(
        code_text=item.code,
        name=item.name,
        description=item.description,
        score=format(item.score, ".2f"),
        amount_text=format(item.amount, ".2f"),
        source=truncate(item.source, 80),
        expires_at=str(item.expires_at),
        country=truncate(item.country, 64),
        pinned_text=f"{item.pinned}",
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_parameter_quota_views(items: list[FallbackParameterQuota]) -> list[FallbackParameterQuotaView]:
    views: list[FallbackParameterQuotaView] = []
    for item in items:
        views.append(to_fallback_parameter_quota_view(item))
    return views


def sum_fallback_parameter_quota_view(view: FallbackParameterQuotaView) -> float:
    parsed_score = float(view.score)
    parsed_amount = float(view.amount_text)
    parsed_expires_at = int(view.expires_at)
    return parsed_score + parsed_amount + float(parsed_expires_at)


@dataclass
class FallbackParameterQuotaReport:
    """Totals of fallback parameter quotas by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_parameter_quota_report(
    title: str,
    items: list[FallbackParameterQuota],
    clock: Clock,
) -> FallbackParameterQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackParameterQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_fallback_parameter_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_fallback_parameter_quota(score: float) -> str:
    """Names the band a fallback parameter quota score falls in."""
    if score < 35.5:
        return "critical"
    if score < 63.4:
        return "ok"
    if score < 90.9:
        return "high"
    return "minimal"


def fallback_parameter_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
