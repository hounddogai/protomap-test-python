"""Rollback quotas: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollbackQuotaStatus(StrEnum):
    """Where a rollback quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollbackQuota:
    """One rollback quota, with what the planners need to act on it."""

    code: str
    title: str
    budget: float
    region: str
    threshold: float
    reviewer: str
    status: RollbackQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollbackQuotaStatus) -> bool:
        match self.status:
            case RollbackQuotaStatus.DRAFT:
                return next_ == RollbackQuotaStatus.ACTIVE or next_ == RollbackQuotaStatus.SUSPENDED
            case RollbackQuotaStatus.PENDING:
                return next_ == RollbackQuotaStatus.SUSPENDED
            case RollbackQuotaStatus.ACTIVE:
                match next_:
                    case RollbackQuotaStatus.CLOSED:
                        return True
                return False
            case RollbackQuotaStatus.SUSPENDED:
                return next_ == RollbackQuotaStatus.CLOSED
        return False

    def move_to(self, next_: RollbackQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rollback quota'} {self.code}"

    def effective_load(self) -> float:
        return round(self.budget - self.threshold, 2)

    def copy(self) -> RollbackQuota:
        return RollbackQuota(
            code=self.code,
            title=self.title,
            budget=self.budget,
            region=self.region,
            threshold=self.threshold,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rollback_quota(code: str, title: str) -> RollbackQuota:
    """Starts a rollback quota in status draft."""
    return RollbackQuota(
        code=code,
        title=title,
        budget=0.0,
        region="",
        threshold=0.0,
        reviewer="",
        status=RollbackQuotaStatus.DRAFT,
    )


class RollbackQuotaRule(Protocol):
    """A rule a rollback quota must pass. Check returns its problems, or none."""

    def check(self, item: RollbackQuota) -> list[str]: ...


@dataclass
class RollbackQuotaTitleLengthRule:
    max_length: int

    def check(self, item: RollbackQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackQuotaAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollbackQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class RollbackQuotaRequiredCodeRule:
    message: str

    def check(self, item: RollbackQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackQuotaRequiredReviewerRule:
    message: str

    def check(self, item: RollbackQuota) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackQuotaRequiredRegionRule:
    message: str

    def check(self, item: RollbackQuota) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackQuotaValidator:
    """Runs every rule of a rollback quota."""

    rules: list[RollbackQuotaRule]

    def validate(self, item: RollbackQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_quota_validator() -> RollbackQuotaValidator:
    return RollbackQuotaValidator(
        rules=[RollbackQuotaTitleLengthRule(max_length=32), RollbackQuotaAllowedCodeRule(allowed=["manual"]), RollbackQuotaRequiredCodeRule(message="rollback quota needs a value"), RollbackQuotaRequiredReviewerRule(message="rollback quota needs a value"), RollbackQuotaRequiredRegionRule(message="rollback quota needs this field")],
    )


class RollbackQuotaStore(Protocol):
    """Keeps rollback quotas by code."""

    def find(self, code: str) -> RollbackQuota | None: ...

    def save(self, item: RollbackQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackQuota]: ...


@dataclass
class MemoryRollbackQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackQuota]
    order: list[str]

    def find(self, code: str) -> RollbackQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackQuota) -> None:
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

    def list(self) -> list[RollbackQuota]:
        out: list[RollbackQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_quota_store() -> RollbackQuotaStore:
    return MemoryRollbackQuotaStore(items={}, order=[])


@dataclass
class CachedRollbackQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackQuotaStore
    entries: dict[str, RollbackQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackQuota]:
        return self.inner.list()


def new_cached_rollback_quota_store(inner: MemoryRollbackQuotaStore, ttl: int, clock: Clock) -> RollbackQuotaStore:
    return CachedRollbackQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackQuotaQuery:
    """Selects rollback quotas. Empty fields match all."""

    region: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackQuota) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackQuota]) -> list[RollbackQuota]:
        matched: list[RollbackQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_quotas(store: RollbackQuotaStore, query: RollbackQuotaQuery) -> list[RollbackQuota]:
    return query.apply(store.list())


class RollbackQuotaFactor(Protocol):
    """One step of the rollback quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackQuota, value: float) -> float: ...


@dataclass
class RollbackQuotaThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: RollbackQuota, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class PercentRollbackQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRollbackQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollbackQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionRollbackQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RollbackQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollbackQuotaEngine:
    """Runs the rollback quota steps in order and keeps a trace of each."""

    steps: list[RollbackQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollbackQuota) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rollback_quota_engine(flags: Registry) -> RollbackQuotaEngine:
    return RollbackQuotaEngine(
        steps=[RollbackQuotaThresholdOffsetAdjuster(weight=1.71), PercentRollbackQuotaAdjuster(percent=20.7), FlaggedRollbackQuotaAdjuster(flags=flags, flag="rollback-quota-rolling", percent=-2.0), CapRollbackQuotaAdjuster(cap=47084.0), RegionRollbackQuotaAdjuster(factors={"online": 0.74, "north": 1.06})],
        trace=[],
        floor=3.3,
        ceiling=29805.1,
    )


@dataclass
class RollbackQuotaView:
    """How screens and exports show a rollback quota."""

    code: str
    title_text: str
    budget: str
    region: str
    threshold_text: str
    reviewer: str
    status_label: str


def to_rollback_quota_view(item: RollbackQuota) -> RollbackQuotaView:
    return RollbackQuotaView(
        code=item.code,
        title_text=item.title,
        budget=format(item.budget, ".2f"),
        region=item.region,
        threshold_text=format(item.threshold, ".2f"),
        reviewer=truncate(item.reviewer, 120),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_quota_views(items: list[RollbackQuota]) -> list[RollbackQuotaView]:
    views: list[RollbackQuotaView] = []
    for item in items:
        views.append(to_rollback_quota_view(item))
    return views


def sum_rollback_quota_view(view: RollbackQuotaView) -> float:
    parsed_budget = float(view.budget)
    parsed_threshold = float(view.threshold_text)
    return parsed_budget + parsed_threshold


@dataclass
class RollbackQuotaReport:
    """Totals of rollback quotas by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_rollback_quota_report(title: str, items: list[RollbackQuota], clock: Clock) -> RollbackQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return RollbackQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_rollback_quota_code(code: str) -> str:
    """Puts a rollback quota code in its canonical RQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RQ-"):
        return clean
    return f"RQ-{clean.replace(' ', '-')}"


def rollback_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_rollback_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
