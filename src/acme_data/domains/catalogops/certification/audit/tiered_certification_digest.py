"""Tiered certification digests: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class TieredCertificationDigestStatus(StrEnum):
    """Where a tiered certification digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredCertificationDigest:
    """A tiered certification digest. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    ceiling: float
    segment: str
    duration_minutes: int
    source: str
    status: TieredCertificationDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCertificationDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredCertificationDigestStatus) -> bool:
        match self.status:
            case TieredCertificationDigestStatus.NEW:
                match next_:
                    case TieredCertificationDigestStatus.QUEUED | TieredCertificationDigestStatus.RUNNING:
                        return True
                return False
            case TieredCertificationDigestStatus.QUEUED:
                match next_:
                    case TieredCertificationDigestStatus.RUNNING:
                        return True
                return False
            case TieredCertificationDigestStatus.RUNNING:
                match next_:
                    case TieredCertificationDigestStatus.DONE | TieredCertificationDigestStatus.FAILED:
                        return True
                return False
            case TieredCertificationDigestStatus.DONE:
                return next_ == TieredCertificationDigestStatus.FAILED
        return False

    def move_to(self, next_: TieredCertificationDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered certification digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(float(self.retries) + float(self.duration_minutes), 2)

    def copy(self) -> TieredCertificationDigest:
        return TieredCertificationDigest(
            code=self.code,
            name=self.name,
            retries=self.retries,
            ceiling=self.ceiling,
            segment=self.segment,
            duration_minutes=self.duration_minutes,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_certification_digest(code: str, name: str) -> TieredCertificationDigest:
    """Starts a tiered certification digest in status new."""
    return TieredCertificationDigest(
        code=code,
        name=name,
        retries=0,
        ceiling=0.0,
        segment="",
        duration_minutes=0,
        source="",
        status=TieredCertificationDigestStatus.NEW,
    )


class TieredCertificationDigestRule(Protocol):
    """A rule a tiered certification digest must pass. Check returns its problems, or none."""

    def check(self, item: TieredCertificationDigest) -> list[str]: ...


@dataclass
class TieredCertificationDigestCodePrefixRule:
    prefix: str

    def check(self, item: TieredCertificationDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredCertificationDigestRequiredSegmentRule:
    message: str

    def check(self, item: TieredCertificationDigest) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCertificationDigestRequiredSourceRule:
    message: str

    def check(self, item: TieredCertificationDigest) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCertificationDigestValidator:
    """Runs every rule of a tiered certification digest."""

    rules: list[TieredCertificationDigestRule]

    def validate(self, item: TieredCertificationDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredCertificationDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCertificationDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_certification_digest_validator() -> TieredCertificationDigestValidator:
    return TieredCertificationDigestValidator(
        rules=[TieredCertificationDigestCodePrefixRule(prefix="OPS"), TieredCertificationDigestRequiredSegmentRule(message="tiered certification digest needs an entry"), TieredCertificationDigestRequiredSourceRule(message="tiered certification digest needs an entry")],
    )


class TieredCertificationDigestStore(Protocol):
    """Keeps tiered certification digests by code."""

    def find(self, code: str) -> TieredCertificationDigest | None: ...

    def save(self, item: TieredCertificationDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCertificationDigest]: ...


@dataclass
class MemoryTieredCertificationDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCertificationDigest]
    order: list[str]

    def find(self, code: str) -> TieredCertificationDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCertificationDigest) -> None:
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

    def list(self) -> list[TieredCertificationDigest]:
        out: list[TieredCertificationDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_certification_digest_store() -> TieredCertificationDigestStore:
    return MemoryTieredCertificationDigestStore(items={}, order=[])


@dataclass
class CachedTieredCertificationDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCertificationDigestStore
    entries: dict[str, TieredCertificationDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCertificationDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCertificationDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCertificationDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCertificationDigest]:
        return self.inner.list()


def new_cached_tiered_certification_digest_store(
    inner: MemoryTieredCertificationDigestStore,
    ttl: int,
    clock: Clock,
) -> TieredCertificationDigestStore:
    return CachedTieredCertificationDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCertificationDigestQuery:
    """Selects tiered certification digests. Empty fields match all."""

    segment: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCertificationDigest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCertificationDigest]) -> list[TieredCertificationDigest]:
        matched: list[TieredCertificationDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_certification_digests(
    store: TieredCertificationDigestStore,
    query: TieredCertificationDigestQuery,
) -> list[TieredCertificationDigest]:
    return query.apply(store.list())


class TieredCertificationDigestModifier(Protocol):
    """One step of the tiered certification digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCertificationDigest, value: float) -> float: ...


@dataclass
class PercentTieredCertificationDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredCertificationDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredCertificationDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredCertificationDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentTieredCertificationDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: TieredCertificationDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCertificationDigestEngine:
    """Runs the tiered certification digest steps in order and keeps a trace of each."""

    steps: list[TieredCertificationDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredCertificationDigest) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[TieredCertificationDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_certification_digest_engine() -> TieredCertificationDigestEngine:
    return TieredCertificationDigestEngine(
        steps=[PercentTieredCertificationDigestAdjuster(percent=4.2), CapTieredCertificationDigestAdjuster(cap=30362.0), SegmentTieredCertificationDigestAdjuster(factors={"south": 1.24})],
        trace=[],
        floor=4.5,
        ceiling=42276.6,
    )


@dataclass
class TieredCertificationDigestView:
    """How screens and exports show a tiered certification digest."""

    code: str
    name: str
    retries_text: str
    ceiling_text: str
    segment: str
    duration_minutes_text: str
    source: str
    status_label: str


def to_tiered_certification_digest_view(item: TieredCertificationDigest) -> TieredCertificationDigestView:
    return TieredCertificationDigestView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 120),
        retries_text=str(item.retries),
        ceiling_text=format(item.ceiling, ".2f"),
        segment=item.segment,
        duration_minutes_text=str(item.duration_minutes),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_certification_digest_views(
    items: list[TieredCertificationDigest],
) -> list[TieredCertificationDigestView]:
    views: list[TieredCertificationDigestView] = []
    for item in items:
        views.append(to_tiered_certification_digest_view(item))
    return views


def sum_tiered_certification_digest_view(view: TieredCertificationDigestView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_ceiling = float(view.ceiling_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_retries) + parsed_ceiling + float(parsed_duration_minutes)


def tiered_certification_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39084.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39084.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_certification_digest(score: float) -> str:
    """Names the band a tiered certification digest score falls in."""
    if score < 36.4:
        return "critical"
    if score < 37.8:
        return "watch"
    return "low"


def normalize_tiered_certification_digest_code(code: str) -> str:
    """Puts a tiered certification digest code in its canonical TCD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCD-"):
        return clean
    return f"TCD-{clean.replace(' ', '-')}"
