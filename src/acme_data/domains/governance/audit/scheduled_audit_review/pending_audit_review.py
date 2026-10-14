"""Pending audit reviews: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.review.global_access_request_item import (
    normalize_global_access_request_item_code,
)
from acme_data.domains.governance.access_request.review.global_access_request_quota import GlobalAccessRequestQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingAuditReviewStatus(StrEnum):
    """Where a pending audit review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingAuditReview:
    """A pending audit review. Its code is unique within a tenant."""

    code: str
    name: str
    batch_size: int
    bytes_scanned: int
    contact_email: str
    minimum: float
    ceiling: float
    source: str
    retries: int
    status: PendingAuditReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAuditReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingAuditReviewStatus) -> bool:
        match self.status:
            case PendingAuditReviewStatus.NEW:
                return next_ == PendingAuditReviewStatus.RUNNING or next_ == PendingAuditReviewStatus.DONE
            case PendingAuditReviewStatus.QUEUED:
                return next_ == PendingAuditReviewStatus.DONE
            case PendingAuditReviewStatus.RUNNING:
                return next_ == PendingAuditReviewStatus.DONE or next_ == PendingAuditReviewStatus.FAILED
            case PendingAuditReviewStatus.DONE:
                match next_:
                    case PendingAuditReviewStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingAuditReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending audit review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(self.minimum * float(self.bytes_scanned), 2)

    def copy(self) -> PendingAuditReview:
        return PendingAuditReview(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            bytes_scanned=self.bytes_scanned,
            contact_email=self.contact_email,
            minimum=self.minimum,
            ceiling=self.ceiling,
            source=self.source,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_pending_audit_review(code: str, name: str) -> PendingAuditReview:
    """Starts a pending audit review in status new."""
    return PendingAuditReview(
        code=code,
        name=name,
        batch_size=0,
        bytes_scanned=0,
        contact_email="",
        minimum=0.0,
        ceiling=0.0,
        source="",
        retries=0,
        status=PendingAuditReviewStatus.NEW,
    )


class PendingAuditReviewRule(Protocol):
    """A rule a pending audit review must pass. Check returns its problems, or none."""

    def check(self, item: PendingAuditReview) -> list[str]: ...


@dataclass
class PendingAuditReviewBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PendingAuditReview) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class PendingAuditReviewCodePrefixRule:
    prefix: str

    def check(self, item: PendingAuditReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingAuditReviewCodeLengthRule:
    max_length: int

    def check(self, item: PendingAuditReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAuditReviewRequiredContactEmailRule:
    message: str

    def check(self, item: PendingAuditReview) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAuditReviewValidator:
    """Runs every rule of a pending audit review."""

    rules: list[PendingAuditReviewRule]

    def validate(self, item: PendingAuditReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingAuditReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAuditReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_audit_review_validator() -> PendingAuditReviewValidator:
    return PendingAuditReviewValidator(
        rules=[PendingAuditReviewBytesScannedRangeRule(min=80, max=86400), PendingAuditReviewCodePrefixRule(prefix="OPS"), PendingAuditReviewCodeLengthRule(max_length=1000), PendingAuditReviewRequiredContactEmailRule(message="pending audit review needs a value")],
    )


class PendingAuditReviewStore(Protocol):
    """Keeps pending audit reviews by code."""

    def find(self, code: str) -> PendingAuditReview | None: ...

    def save(self, item: PendingAuditReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAuditReview]: ...


@dataclass
class MemoryPendingAuditReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAuditReview]
    order: list[str]

    def find(self, code: str) -> PendingAuditReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAuditReview) -> None:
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

    def list(self) -> list[PendingAuditReview]:
        out: list[PendingAuditReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_audit_review_store() -> PendingAuditReviewStore:
    return MemoryPendingAuditReviewStore(items={}, order=[])


@dataclass
class CachedPendingAuditReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAuditReviewStore
    entries: dict[str, PendingAuditReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAuditReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAuditReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAuditReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAuditReview]:
        return self.inner.list()


def new_cached_pending_audit_review_store(
    inner: MemoryPendingAuditReviewStore,
    ttl: int,
    clock: Clock,
) -> PendingAuditReviewStore:
    return CachedPendingAuditReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingAuditReviewQuery:
    """Selects pending audit reviews. Empty fields match all."""

    source: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAuditReview) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAuditReview]) -> list[PendingAuditReview]:
        matched: list[PendingAuditReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_audit_reviews(
    store: PendingAuditReviewStore,
    query: PendingAuditReviewQuery,
) -> list[PendingAuditReview]:
    return query.apply(store.list())


class PendingAuditReviewStep(Protocol):
    """One step of the pending audit review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingAuditReview, value: float) -> float: ...


@dataclass
class RoundingPendingAuditReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingAuditReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourcePendingAuditReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PendingAuditReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingAuditReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingAuditReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingAuditReviewMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: PendingAuditReview, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class CapPendingAuditReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingAuditReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPendingAuditReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingAuditReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingAuditReviewEngine:
    """Runs the pending audit review steps in order and keeps a trace of each."""

    steps: list[PendingAuditReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingAuditReview) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingAuditReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_audit_review_engine(flags: Registry) -> PendingAuditReviewEngine:
    return PendingAuditReviewEngine(
        steps=[RoundingPendingAuditReviewAdjuster(step=0.1), SourcePendingAuditReviewAdjuster(factors={"west": 1.25, "south": 0.76, "online": 0.96}), FlaggedPendingAuditReviewAdjuster(flags=flags, flag="pending-audit-review-adaptive", percent=9.1), PendingAuditReviewMinimumOffsetAdjuster(weight=1.41), CapPendingAuditReviewAdjuster(cap=14540.0), MinimumPendingAuditReviewAdjuster(minimum=8.1)],
        trace=[],
        floor=2.6,
        ceiling=94889.2,
    )


def classify_pending_audit_review(score: float) -> str:
    """Names the band a pending audit review score falls in."""
    if score < 17.9:
        return "ok"
    if score < 91.2:
        return "medium"
    return "low"


def probe_pending_audit_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-audit-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_access_request_quotas_for_review(items: list[GlobalAccessRequestQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_pending_audit_reviews_from_quota(items: list[GlobalAccessRequestQuota]) -> list[PendingAuditReview]:
    out: list[PendingAuditReview] = []
    for item in items:
        derived = new_pending_audit_review(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_pending_audit_review(item: PendingAuditReview) -> str:
    return normalize_global_access_request_item_code(item.code)
