"""Glossary term quotas: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.quota.certification_rollup import certification_rollup_weight
from acme_data.domains.catalogops.certification.quota.regional_certification_claim import RegionalCertificationClaim
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class GlossaryTermQuotaStatus(StrEnum):
    """Where a glossary term quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlossaryTermQuota:
    """A glossary term quota. Its code is unique within a tenant."""

    code: str
    name: str
    margin: float
    updated_at: int
    summary: str
    capacity: int
    discount: float
    bytes_scanned: int
    status: GlossaryTermQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermQuotaStatus) -> bool:
        match self.status:
            case GlossaryTermQuotaStatus.NEW:
                match next_:
                    case GlossaryTermQuotaStatus.RUNNING | GlossaryTermQuotaStatus.FAILED:
                        return True
                return False
            case GlossaryTermQuotaStatus.QUEUED:
                return next_ == GlossaryTermQuotaStatus.RUNNING or next_ == GlossaryTermQuotaStatus.DONE
            case GlossaryTermQuotaStatus.RUNNING:
                match next_:
                    case GlossaryTermQuotaStatus.FAILED:
                        return True
                return False
            case GlossaryTermQuotaStatus.DONE:
                match next_:
                    case GlossaryTermQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'glossary term quota'} {self.code}"

    def projected_total(self) -> float:
        return round(self.discount * float(self.updated_at), 2)

    def copy(self) -> GlossaryTermQuota:
        return GlossaryTermQuota(
            code=self.code,
            name=self.name,
            margin=self.margin,
            updated_at=self.updated_at,
            summary=self.summary,
            capacity=self.capacity,
            discount=self.discount,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_glossary_term_quota(code: str, name: str) -> GlossaryTermQuota:
    """Starts a glossary term quota in status new."""
    return GlossaryTermQuota(
        code=code,
        name=name,
        margin=0.0,
        updated_at=0,
        summary="",
        capacity=0,
        discount=0.0,
        bytes_scanned=0,
        status=GlossaryTermQuotaStatus.NEW,
    )


class GlossaryTermQuotaRule(Protocol):
    """A rule a glossary term quota must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermQuota) -> list[str]: ...


@dataclass
class GlossaryTermQuotaCapacityRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermQuota) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermQuotaRequiredSummaryRule:
    message: str

    def check(self, item: GlossaryTermQuota) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermQuotaNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermQuotaRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermQuotaAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: GlossaryTermQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is above maximum"]
        return []


@dataclass
class GlossaryTermQuotaCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermQuotaValidator:
    """Runs every rule of a glossary term quota."""

    rules: list[GlossaryTermQuotaRule]

    def validate(self, item: GlossaryTermQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_quota_validator() -> GlossaryTermQuotaValidator:
    return GlossaryTermQuotaValidator(
        rules=[GlossaryTermQuotaCapacityRangeRule(min=80, max=255), GlossaryTermQuotaRequiredSummaryRule(message="glossary term quota needs this field"), GlossaryTermQuotaNameLengthRule(max_length=32), GlossaryTermQuotaRequiredCodeRule(message="glossary term quota needs this field"), GlossaryTermQuotaAllowedSummaryRule(allowed=["scheduled"]), GlossaryTermQuotaCodePrefixRule(prefix="OPS")],
    )


class GlossaryTermQuotaStore(Protocol):
    """Keeps glossary term quotas by code."""

    def find(self, code: str) -> GlossaryTermQuota | None: ...

    def save(self, item: GlossaryTermQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermQuota]: ...


@dataclass
class MemoryGlossaryTermQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermQuota]
    order: list[str]

    def find(self, code: str) -> GlossaryTermQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermQuota) -> None:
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

    def list(self) -> list[GlossaryTermQuota]:
        out: list[GlossaryTermQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_quota_store() -> GlossaryTermQuotaStore:
    return MemoryGlossaryTermQuotaStore(items={}, order=[])


@dataclass
class CachedGlossaryTermQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermQuotaStore
    entries: dict[str, GlossaryTermQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermQuota]:
        return self.inner.list()


def new_cached_glossary_term_quota_store(
    inner: MemoryGlossaryTermQuotaStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermQuotaStore:
    return CachedGlossaryTermQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlossaryTermQuotaQuery:
    """Selects glossary term quotas. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermQuota]) -> list[GlossaryTermQuota]:
        matched: list[GlossaryTermQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_quotas(
    store: GlossaryTermQuotaStore,
    query: GlossaryTermQuotaQuery,
) -> list[GlossaryTermQuota]:
    return query.apply(store.list())


class GlossaryTermQuotaStep(Protocol):
    """One step of the glossary term quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermQuota, value: float) -> float: ...


@dataclass
class TieredGlossaryTermQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGlossaryTermQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlossaryTermQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlossaryTermQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameGlossaryTermQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlossaryTermQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlossaryTermQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlossaryTermQuotaEngine:
    """Runs the glossary term quota steps in order and keeps a trace of each."""

    steps: list[GlossaryTermQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlossaryTermQuota) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_glossary_term_quota_engine(flags: Registry) -> GlossaryTermQuotaEngine:
    return GlossaryTermQuotaEngine(
        steps=[TieredGlossaryTermQuotaAdjuster(bounds=[696.0, 4281.0, 6746.0], rates=[0.87, 1.05, 1.14]), CapGlossaryTermQuotaAdjuster(cap=2209.0), MinimumGlossaryTermQuotaAdjuster(minimum=1.1), PercentGlossaryTermQuotaAdjuster(percent=-19.1), NameGlossaryTermQuotaAdjuster(factors={"north": 1.1}), FlaggedGlossaryTermQuotaAdjuster(flags=flags, flag="glossary-term-quota-lenient", percent=-8.5)],
        trace=[],
        floor=2.1,
        ceiling=20816.0,
    )


def glossary_term_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95707.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95707.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_glossary_term_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_glossary_term_quota(score: float) -> str:
    """Names the band a glossary term quota score falls in."""
    if score < 32.2:
        return "critical"
    if score < 35.0:
        return "elevated"
    if score < 61.2:
        return "high"
    return "low"


def glossary_term_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_regional_certification_claims_for_quota(items: list[RegionalCertificationClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_glossary_term_quotas_from_claim(items: list[RegionalCertificationClaim]) -> list[GlossaryTermQuota]:
    out: list[GlossaryTermQuota] = []
    for item in items:
        derived = new_glossary_term_quota(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_glossary_term_quota_extra(item: GlossaryTermQuota) -> float:
    return certification_rollup_weight(6, True)
