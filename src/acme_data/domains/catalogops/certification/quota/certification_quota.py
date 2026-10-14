"""Certification quotas: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationQuotaStatus(StrEnum):
    """Where a certification quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CertificationQuota:
    """A certification quota as the certification team keeps it."""

    code: str
    label: str
    capacity: int
    floor_value: float
    ends_at: int
    starts_at: int
    contact_email: str
    status: CertificationQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CertificationQuotaStatus) -> bool:
        match self.status:
            case CertificationQuotaStatus.PROPOSED:
                return next_ == CertificationQuotaStatus.APPROVED or next_ == CertificationQuotaStatus.REJECTED
            case CertificationQuotaStatus.APPROVED:
                return next_ == CertificationQuotaStatus.WITHDRAWN
            case CertificationQuotaStatus.REJECTED:
                return next_ == CertificationQuotaStatus.WITHDRAWN
        return False

    def move_to(self, next_: CertificationQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'certification quota'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.capacity) - float(self.ends_at), 2)

    def copy(self) -> CertificationQuota:
        return CertificationQuota(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            floor_value=self.floor_value,
            ends_at=self.ends_at,
            starts_at=self.starts_at,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_certification_quota(code: str, label: str) -> CertificationQuota:
    """Starts a certification quota in status proposed."""
    return CertificationQuota(
        code=code,
        label=label,
        capacity=0,
        floor_value=0.0,
        ends_at=0,
        starts_at=0,
        contact_email="",
        status=CertificationQuotaStatus.PROPOSED,
    )


class CertificationQuotaRule(Protocol):
    """A rule a certification quota must pass. Check returns its problems, or none."""

    def check(self, item: CertificationQuota) -> list[str]: ...


@dataclass
class CertificationQuotaRequiredLabelRule:
    message: str

    def check(self, item: CertificationQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationQuotaWindowRule:
    max_span: int

    def check(self, item: CertificationQuota) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class CertificationQuotaAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CertificationQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class CertificationQuotaCodeLengthRule:
    max_length: int

    def check(self, item: CertificationQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationQuotaFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CertificationQuota) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class CertificationQuotaRequiredContactEmailRule:
    message: str

    def check(self, item: CertificationQuota) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationQuotaValidator:
    """Runs every rule of a certification quota."""

    rules: list[CertificationQuotaRule]

    def validate(self, item: CertificationQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_quota_validator() -> CertificationQuotaValidator:
    return CertificationQuotaValidator(
        rules=[CertificationQuotaRequiredLabelRule(message="certification quota needs this field"), CertificationQuotaWindowRule(max_span=120), CertificationQuotaAllowedCodeRule(allowed=["scheduled", "global"]), CertificationQuotaCodeLengthRule(max_length=80), CertificationQuotaFloorValueRangeRule(min=8.0, max=1644.0), CertificationQuotaRequiredContactEmailRule(message="certification quota needs an entry")],
    )


class CertificationQuotaStore(Protocol):
    """Keeps certification quotas by code."""

    def find(self, code: str) -> CertificationQuota | None: ...

    def save(self, item: CertificationQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationQuota]: ...


@dataclass
class MemoryCertificationQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationQuota]
    order: list[str]

    def find(self, code: str) -> CertificationQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationQuota) -> None:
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

    def list(self) -> list[CertificationQuota]:
        out: list[CertificationQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_quota_store() -> CertificationQuotaStore:
    return MemoryCertificationQuotaStore(items={}, order=[])


@dataclass
class CachedCertificationQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationQuotaStore
    entries: dict[str, CertificationQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationQuota]:
        return self.inner.list()


def new_cached_certification_quota_store(
    inner: MemoryCertificationQuotaStore,
    ttl: int,
    clock: Clock,
) -> CertificationQuotaStore:
    return CachedCertificationQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationQuotaQuery:
    """Selects certification quotas. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationQuota]) -> list[CertificationQuota]:
        matched: list[CertificationQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_quotas(
    store: CertificationQuotaStore,
    query: CertificationQuotaQuery,
) -> list[CertificationQuota]:
    return query.apply(store.list())


class CertificationQuotaStep(Protocol):
    """One step of the certification quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationQuota, value: float) -> float: ...


@dataclass
class FlaggedCertificationQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationQuotaStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: CertificationQuota, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TieredCertificationQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCertificationQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CertificationQuotaEngine:
    """Runs the certification quota steps in order and keeps a trace of each."""

    steps: list[CertificationQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CertificationQuota) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_certification_quota_engine(flags: Registry) -> CertificationQuotaEngine:
    return CertificationQuotaEngine(
        steps=[FlaggedCertificationQuotaAdjuster(flags=flags, flag="certification-quota-capped", percent=7.6), CertificationQuotaStartsAtOffsetAdjuster(weight=1.19), TieredCertificationQuotaAdjuster(bounds=[176.0, 2718.0, 6529.0], rates=[0.92, 1.07, 0.95]), RoundingCertificationQuotaAdjuster(step=0.5)],
        trace=[],
        floor=4.6,
        ceiling=33514.1,
    )


@dataclass
class CertificationQuotaReport:
    """Totals of certification quotas by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_certification_quota_report(
    title: str,
    items: list[CertificationQuota],
    clock: Clock,
) -> CertificationQuotaReport:
    groups: dict[str, list[CertificationQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return CertificationQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_certification_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def certification_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def certification_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27428.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27428.0:
            break
        spent += amount
        accepted += 1
    return accepted
