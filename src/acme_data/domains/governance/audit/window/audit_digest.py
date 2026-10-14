"""Audit digests: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AuditDigestStatus(StrEnum):
    """Where a audit digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AuditDigest:
    """A audit digest. Its code is unique within a tenant."""

    code: str
    label: str
    contact_email: str
    segment: str
    drift: float
    visible: bool
    rate: float
    amount: float
    margin: float
    updated_at: int
    status: AuditDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AuditDigestStatus) -> bool:
        match self.status:
            case AuditDigestStatus.PLANNED:
                match next_:
                    case AuditDigestStatus.IN_PROGRESS | AuditDigestStatus.COMPLETED:
                        return True
                return False
            case AuditDigestStatus.SCHEDULED:
                match next_:
                    case AuditDigestStatus.IN_PROGRESS | AuditDigestStatus.CANCELLED:
                        return True
                return False
            case AuditDigestStatus.IN_PROGRESS:
                return next_ == AuditDigestStatus.CANCELLED
            case AuditDigestStatus.COMPLETED:
                return next_ == AuditDigestStatus.CANCELLED
        return False

    def move_to(self, next_: AuditDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'audit digest'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.updated_at) - self.drift, 2)

    def copy(self) -> AuditDigest:
        return AuditDigest(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            segment=self.segment,
            drift=self.drift,
            visible=self.visible,
            rate=self.rate,
            amount=self.amount,
            margin=self.margin,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_audit_digest(code: str, label: str) -> AuditDigest:
    """Starts a audit digest in status planned."""
    return AuditDigest(
        code=code,
        label=label,
        contact_email="",
        segment="",
        drift=0.0,
        visible=False,
        rate=0.0,
        amount=0.0,
        margin=0.0,
        updated_at=0,
        status=AuditDigestStatus.PLANNED,
    )


class AuditDigestRule(Protocol):
    """A rule a audit digest must pass. Check returns its problems, or none."""

    def check(self, item: AuditDigest) -> list[str]: ...


@dataclass
class AuditDigestRateRangeRule:
    min: float
    max: float

    def check(self, item: AuditDigest) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditDigestMarginRangeRule:
    min: float
    max: float

    def check(self, item: AuditDigest) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditDigestCodeLengthRule:
    max_length: int

    def check(self, item: AuditDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditDigestCodePrefixRule:
    prefix: str

    def check(self, item: AuditDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditDigestRequiredContactEmailRule:
    message: str

    def check(self, item: AuditDigest) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditDigestDriftRangeRule:
    min: float
    max: float

    def check(self, item: AuditDigest) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class AuditDigestValidator:
    """Runs every rule of a audit digest."""

    rules: list[AuditDigestRule]

    def validate(self, item: AuditDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_digest_validator() -> AuditDigestValidator:
    return AuditDigestValidator(
        rules=[AuditDigestRateRangeRule(min=4.6, max=1686.0), AuditDigestMarginRangeRule(min=2.2, max=688.1), AuditDigestCodeLengthRule(max_length=16), AuditDigestCodePrefixRule(prefix="OPS"), AuditDigestRequiredContactEmailRule(message="audit digest needs this field"), AuditDigestDriftRangeRule(min=9.2, max=3566.4)],
    )


class AuditDigestStore(Protocol):
    """Keeps audit digests by code."""

    def find(self, code: str) -> AuditDigest | None: ...

    def save(self, item: AuditDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditDigest]: ...


@dataclass
class MemoryAuditDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditDigest]
    order: list[str]

    def find(self, code: str) -> AuditDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditDigest) -> None:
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

    def list(self) -> list[AuditDigest]:
        out: list[AuditDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_digest_store() -> AuditDigestStore:
    return MemoryAuditDigestStore(items={}, order=[])


@dataclass
class CachedAuditDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditDigestStore
    entries: dict[str, AuditDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditDigest]:
        return self.inner.list()


def new_cached_audit_digest_store(inner: MemoryAuditDigestStore, ttl: int, clock: Clock) -> AuditDigestStore:
    return CachedAuditDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditDigestQuery:
    """Selects audit digests. Empty fields match all."""

    segment: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditDigest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditDigest]) -> list[AuditDigest]:
        matched: list[AuditDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_digests(store: AuditDigestStore, query: AuditDigestQuery) -> list[AuditDigest]:
    return query.apply(store.list())


class AuditDigestFactor(Protocol):
    """One step of the audit digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditDigest, value: float) -> float: ...


@dataclass
class TieredAuditDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAuditDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAuditDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAuditDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AuditDigestRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: AuditDigest, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class MinimumAuditDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AuditDigestEngine:
    """Runs the audit digest steps in order and keeps a trace of each."""

    steps: list[AuditDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AuditDigest) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_audit_digest_engine(flags: Registry) -> AuditDigestEngine:
    return AuditDigestEngine(
        steps=[TieredAuditDigestAdjuster(bounds=[1203.0, 3615.0, 8949.0], rates=[1.01, 0.89, 1.06]), PercentAuditDigestAdjuster(percent=24.2), RoundingAuditDigestAdjuster(step=5.0), FlaggedAuditDigestAdjuster(flags=flags, flag="audit-digest-legacy", percent=0.2), AuditDigestRateOffsetAdjuster(weight=0.15), MinimumAuditDigestAdjuster(minimum=26.9)],
        trace=[],
        floor=2.9,
        ceiling=84409.2,
    )


@dataclass
class AuditDigestView:
    """How screens and exports show a audit digest."""

    code: str
    label: str
    contact_email: str
    segment_text: str
    drift: str
    visible: str
    rate: str
    amount: str
    margin: str
    updated_at: str
    status_label: str


def to_audit_digest_view(item: AuditDigest) -> AuditDigestView:
    return AuditDigestView(
        code=item.code,
        label=truncate(item.label, 120),
        contact_email=item.contact_email,
        segment_text=item.segment,
        drift=format(item.drift, ".2f"),
        visible=f"{item.visible}",
        rate=format(item.rate, ".2f"),
        amount=format(item.amount, ".2f"),
        margin=format(item.margin, ".2f"),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_audit_digest_views(items: list[AuditDigest]) -> list[AuditDigestView]:
    views: list[AuditDigestView] = []
    for item in items:
        views.append(to_audit_digest_view(item))
    return views


def sum_audit_digest_view(view: AuditDigestView) -> float:
    parsed_drift = float(view.drift)
    parsed_rate = float(view.rate)
    parsed_amount = float(view.amount)
    return parsed_drift + parsed_rate + parsed_amount


@dataclass
class AuditDigestDesk:
    """Moves audit digests through their life cycle and keeps a journal of what it did."""

    store: AuditDigestStore
    validator: AuditDigestValidator
    clock: Clock
    journal: list[str]
    engine: AuditDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditDigestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditDigestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit digest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_audit_digest_desk(store: AuditDigestStore, clock: Clock, flags: Registry) -> AuditDigestDesk:
    return AuditDigestDesk(
        store=store,
        validator=default_audit_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_audit_digest_engine(flags),
    )


def audit_digest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_audit_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_audit_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_audit_digest(score: float) -> str:
    """Names the band a audit digest score falls in."""
    if score < 17.8:
        return "elevated"
    if score < 36.2:
        return "high"
    if score < 41.1:
        return "critical"
    if score < 60.9:
        return "medium"
    return "watch"
