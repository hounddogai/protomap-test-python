"""Capped domain digests: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class CappedDomainDigestStatus(StrEnum):
    """Where a capped domain digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedDomainDigest:
    """A capped domain digest as the domain team keeps it."""

    code: str
    label: str
    created_at: int
    owner_id: str
    currency: str
    rate: float
    status: CappedDomainDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDomainDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedDomainDigestStatus) -> bool:
        match self.status:
            case CappedDomainDigestStatus.NEW:
                return next_ == CappedDomainDigestStatus.RUNNING or next_ == CappedDomainDigestStatus.FAILED
            case CappedDomainDigestStatus.QUEUED:
                return next_ == CappedDomainDigestStatus.RUNNING or next_ == CappedDomainDigestStatus.DONE
            case CappedDomainDigestStatus.RUNNING:
                return next_ == CappedDomainDigestStatus.DONE or next_ == CappedDomainDigestStatus.FAILED
            case CappedDomainDigestStatus.DONE:
                return next_ == CappedDomainDigestStatus.FAILED
        return False

    def move_to(self, next_: CappedDomainDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped domain digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_load(self) -> float:
        return round(self.rate - float(self.created_at), 2)

    def copy(self) -> CappedDomainDigest:
        return CappedDomainDigest(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            owner_id=self.owner_id,
            currency=self.currency,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_domain_digest(code: str, label: str) -> CappedDomainDigest:
    """Starts a capped domain digest in status new."""
    return CappedDomainDigest(
        code=code,
        label=label,
        created_at=0,
        owner_id="",
        currency="",
        rate=0.0,
        status=CappedDomainDigestStatus.NEW,
    )


class CappedDomainDigestRule(Protocol):
    """A rule a capped domain digest must pass. Check returns its problems, or none."""

    def check(self, item: CappedDomainDigest) -> list[str]: ...


@dataclass
class CappedDomainDigestRequiredOwnerIdRule:
    message: str

    def check(self, item: CappedDomainDigest) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDomainDigestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CappedDomainDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class CappedDomainDigestRequiredLabelRule:
    message: str

    def check(self, item: CappedDomainDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDomainDigestRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedDomainDigest) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class CappedDomainDigestValidator:
    """Runs every rule of a capped domain digest."""

    rules: list[CappedDomainDigestRule]

    def validate(self, item: CappedDomainDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedDomainDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDomainDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_domain_digest_validator() -> CappedDomainDigestValidator:
    return CappedDomainDigestValidator(
        rules=[CappedDomainDigestRequiredOwnerIdRule(message="capped domain digest needs an entry"), CappedDomainDigestAllowedLabelRule(allowed=[]), CappedDomainDigestRequiredLabelRule(message="capped domain digest needs an entry"), CappedDomainDigestRateRangeRule(min=3.1, max=4257.3)],
    )


class CappedDomainDigestStore(Protocol):
    """Keeps capped domain digests by code."""

    def find(self, code: str) -> CappedDomainDigest | None: ...

    def save(self, item: CappedDomainDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDomainDigest]: ...


@dataclass
class MemoryCappedDomainDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDomainDigest]
    order: list[str]

    def find(self, code: str) -> CappedDomainDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDomainDigest) -> None:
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

    def list(self) -> list[CappedDomainDigest]:
        out: list[CappedDomainDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_domain_digest_store() -> CappedDomainDigestStore:
    return MemoryCappedDomainDigestStore(items={}, order=[])


@dataclass
class CachedCappedDomainDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDomainDigestStore
    entries: dict[str, CappedDomainDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDomainDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDomainDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDomainDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDomainDigest]:
        return self.inner.list()


def new_cached_capped_domain_digest_store(
    inner: MemoryCappedDomainDigestStore,
    ttl: int,
    clock: Clock,
) -> CappedDomainDigestStore:
    return CachedCappedDomainDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedDomainDigestQuery:
    """Selects capped domain digests. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDomainDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDomainDigest]) -> list[CappedDomainDigest]:
        matched: list[CappedDomainDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_domain_digests(
    store: CappedDomainDigestStore,
    query: CappedDomainDigestQuery,
) -> list[CappedDomainDigest]:
    return query.apply(store.list())


class CappedDomainDigestStep(Protocol):
    """One step of the capped domain digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedDomainDigest, value: float) -> float: ...


@dataclass
class FlaggedCappedDomainDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedDomainDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelCappedDomainDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedDomainDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedDomainDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedDomainDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedDomainDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedDomainDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedDomainDigestEngine:
    """Runs the capped domain digest steps in order and keeps a trace of each."""

    steps: list[CappedDomainDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedDomainDigest) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedDomainDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_domain_digest_engine(flags: Registry) -> CappedDomainDigestEngine:
    return CappedDomainDigestEngine(
        steps=[FlaggedCappedDomainDigestAdjuster(flags=flags, flag="capped-domain-digest-legacy", percent=-0.7), LabelCappedDomainDigestAdjuster(factors={"south": 0.88, "retail": 1.12, "east": 0.82}), MinimumCappedDomainDigestAdjuster(minimum=49.4), PercentCappedDomainDigestAdjuster(percent=-14.3)],
        trace=[],
        floor=3.4,
        ceiling=32510.0,
    )


@dataclass
class CappedDomainDigestView:
    """How screens and exports show a capped domain digest."""

    code: str
    label: str
    created_at: str
    owner_id_text: str
    currency_text: str
    rate: str
    status_label: str


def to_capped_domain_digest_view(item: CappedDomainDigest) -> CappedDomainDigestView:
    return CappedDomainDigestView(
        code=truncate(item.code, 80),
        label=item.label,
        created_at=str(item.created_at),
        owner_id_text=truncate(item.owner_id, 80),
        currency_text=truncate(item.currency, 80),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_domain_digest_views(items: list[CappedDomainDigest]) -> list[CappedDomainDigestView]:
    views: list[CappedDomainDigestView] = []
    for item in items:
        views.append(to_capped_domain_digest_view(item))
    return views


def sum_capped_domain_digest_view(view: CappedDomainDigestView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_rate = float(view.rate)
    return float(parsed_created_at) + parsed_rate


def capped_domain_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_capped_domain_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
