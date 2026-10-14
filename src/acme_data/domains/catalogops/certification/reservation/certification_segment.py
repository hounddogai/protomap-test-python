"""Certification segments: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.manifests.tag_policy_budget import tag_policy_budget_bucket
from acme_data.domains.catalogops.tag_policy.manifests.tag_policy_snapshot import TagPolicySnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CertificationSegmentStatus(StrEnum):
    """Where a certification segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CertificationSegment:
    """One certification segment, with what the planners need to act on it."""

    code: str
    name: str
    budget: float
    drift: float
    country: str
    source: str
    score: float
    updated_at: int
    pinned: bool
    status: CertificationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CertificationSegmentStatus) -> bool:
        match self.status:
            case CertificationSegmentStatus.REQUESTED:
                return next_ == CertificationSegmentStatus.EXPIRED
            case CertificationSegmentStatus.GRANTED:
                match next_:
                    case CertificationSegmentStatus.REVOKED:
                        return True
                return False
            case CertificationSegmentStatus.REVOKED:
                match next_:
                    case CertificationSegmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'certification segment'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.drift - self.score, 2)

    def copy(self) -> CertificationSegment:
        return CertificationSegment(
            code=self.code,
            name=self.name,
            budget=self.budget,
            drift=self.drift,
            country=self.country,
            source=self.source,
            score=self.score,
            updated_at=self.updated_at,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_certification_segment(code: str, name: str) -> CertificationSegment:
    """Starts a certification segment in status requested."""
    return CertificationSegment(
        code=code,
        name=name,
        budget=0.0,
        drift=0.0,
        country="",
        source="",
        score=0.0,
        updated_at=0,
        pinned=False,
        status=CertificationSegmentStatus.REQUESTED,
    )


class CertificationSegmentRule(Protocol):
    """A rule a certification segment must pass. Check returns its problems, or none."""

    def check(self, item: CertificationSegment) -> list[str]: ...


@dataclass
class CertificationSegmentRequiredSourceRule:
    message: str

    def check(self, item: CertificationSegment) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationSegmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: CertificationSegment) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationSegmentCountryLengthRule:
    max_length: int

    def check(self, item: CertificationSegment) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationSegmentValidator:
    """Runs every rule of a certification segment."""

    rules: list[CertificationSegmentRule]

    def validate(self, item: CertificationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_segment_validator() -> CertificationSegmentValidator:
    return CertificationSegmentValidator(
        rules=[CertificationSegmentRequiredSourceRule(message="certification segment needs this field"), CertificationSegmentScoreRangeRule(min=9.8, max=864.0), CertificationSegmentCountryLengthRule(max_length=80)],
    )


class CertificationSegmentStore(Protocol):
    """Keeps certification segments by code."""

    def find(self, code: str) -> CertificationSegment | None: ...

    def save(self, item: CertificationSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationSegment]: ...


@dataclass
class MemoryCertificationSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationSegment]
    order: list[str]

    def find(self, code: str) -> CertificationSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationSegment) -> None:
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

    def list(self) -> list[CertificationSegment]:
        out: list[CertificationSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_segment_store() -> CertificationSegmentStore:
    return MemoryCertificationSegmentStore(items={}, order=[])


@dataclass
class CachedCertificationSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationSegmentStore
    entries: dict[str, CertificationSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationSegment]:
        return self.inner.list()


def new_cached_certification_segment_store(
    inner: MemoryCertificationSegmentStore,
    ttl: int,
    clock: Clock,
) -> CertificationSegmentStore:
    return CachedCertificationSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationSegmentQuery:
    """Selects certification segments. Empty fields match all."""

    country: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationSegment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationSegment]) -> list[CertificationSegment]:
        matched: list[CertificationSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_segments(
    store: CertificationSegmentStore,
    query: CertificationSegmentQuery,
) -> list[CertificationSegment]:
    return query.apply(store.list())


class CertificationSegmentFactor(Protocol):
    """One step of the certification segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationSegment, value: float) -> float: ...


@dataclass
class MinimumCertificationSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCertificationSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryCertificationSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CertificationSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCertificationSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationSegmentEngine:
    """Runs the certification segment steps in order and keeps a trace of each."""

    steps: list[CertificationSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CertificationSegment) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[CertificationSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_certification_segment_engine(flags: Registry) -> CertificationSegmentEngine:
    return CertificationSegmentEngine(
        steps=[MinimumCertificationSegmentAdjuster(minimum=16.0), FlaggedCertificationSegmentAdjuster(flags=flags, flag="certification-segment-lenient", percent=4.8), CountryCertificationSegmentAdjuster(factors={"south": 0.84, "north": 0.74}), PercentCertificationSegmentAdjuster(percent=-4.1)],
        trace=[],
        floor=3.1,
        ceiling=32185.6,
    )


@dataclass
class CertificationSegmentView:
    """How screens and exports show a certification segment."""

    code_text: str
    name: str
    budget: str
    drift: str
    country: str
    source: str
    score: str
    updated_at_text: str
    pinned: str
    status_label: str


def to_certification_segment_view(item: CertificationSegment) -> CertificationSegmentView:
    return CertificationSegmentView(
        code_text=item.code,
        name=truncate(item.name, 40),
        budget=format(item.budget, ".2f"),
        drift=format(item.drift, ".2f"),
        country=truncate(item.country, 64),
        source=item.source,
        score=format(item.score, ".2f"),
        updated_at_text=str(item.updated_at),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_certification_segment_views(items: list[CertificationSegment]) -> list[CertificationSegmentView]:
    views: list[CertificationSegmentView] = []
    for item in items:
        views.append(to_certification_segment_view(item))
    return views


def sum_certification_segment_view(view: CertificationSegmentView) -> float:
    parsed_budget = float(view.budget)
    parsed_drift = float(view.drift)
    parsed_score = float(view.score)
    return parsed_budget + parsed_drift + parsed_score


def certification_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def certification_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67385.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67385.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_certification_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def certification_segment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_tag_policy_snapshots_for_segment(items: list[TagPolicySnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_certification_segments_from_snapshot(items: list[TagPolicySnapshot]) -> list[CertificationSegment]:
    out: list[CertificationSegment] = []
    for item in items:
        derived = new_certification_segment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_certification_segment(item: CertificationSegment) -> str:
    return tag_policy_budget_bucket(item.effective_exposure())
