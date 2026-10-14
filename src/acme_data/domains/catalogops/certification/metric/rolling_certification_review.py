"""Rolling certification reviews: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingCertificationReviewStatus(StrEnum):
    """Where a rolling certification review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingCertificationReview:
    """The record of a rolling certification review and its current status."""

    code: str
    title: str
    ends_at: int
    active: bool
    priority: int
    job_id: str
    model_id: str
    rate: float
    category: str
    reviewer: str
    name: str
    status: RollingCertificationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCertificationReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingCertificationReviewStatus) -> bool:
        match self.status:
            case RollingCertificationReviewStatus.IDLE:
                return next_ == RollingCertificationReviewStatus.WARMING
            case RollingCertificationReviewStatus.WARMING:
                return next_ == RollingCertificationReviewStatus.STOPPED
            case RollingCertificationReviewStatus.READY:
                return next_ == RollingCertificationReviewStatus.DRAINING
            case RollingCertificationReviewStatus.DRAINING:
                return next_ == RollingCertificationReviewStatus.STOPPED
        return False

    def move_to(self, next_: RollingCertificationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling certification review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(self.rate + float(self.priority), 2)

    def copy(self) -> RollingCertificationReview:
        return RollingCertificationReview(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            active=self.active,
            priority=self.priority,
            job_id=self.job_id,
            model_id=self.model_id,
            rate=self.rate,
            category=self.category,
            reviewer=self.reviewer,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_certification_review(code: str, title: str) -> RollingCertificationReview:
    """Starts a rolling certification review in status idle."""
    return RollingCertificationReview(
        code=code,
        title=title,
        ends_at=0,
        active=False,
        priority=0,
        job_id="",
        model_id="",
        rate=0.0,
        category="",
        reviewer="",
        name="",
        status=RollingCertificationReviewStatus.IDLE,
    )


class RollingCertificationReviewRule(Protocol):
    """A rule a rolling certification review must pass. Check returns its problems, or none."""

    def check(self, item: RollingCertificationReview) -> list[str]: ...


@dataclass
class RollingCertificationReviewAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: RollingCertificationReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is expired"]
        return []


@dataclass
class RollingCertificationReviewRequiredTitleRule:
    message: str

    def check(self, item: RollingCertificationReview) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCertificationReviewJobIdLengthRule:
    max_length: int

    def check(self, item: RollingCertificationReview) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCertificationReviewTitleLengthRule:
    max_length: int

    def check(self, item: RollingCertificationReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCertificationReviewValidator:
    """Runs every rule of a rolling certification review."""

    rules: list[RollingCertificationReviewRule]

    def validate(self, item: RollingCertificationReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingCertificationReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCertificationReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_certification_review_validator() -> RollingCertificationReviewValidator:
    return RollingCertificationReviewValidator(
        rules=[RollingCertificationReviewAllowedCategoryRule(allowed=["strict", "global"]), RollingCertificationReviewRequiredTitleRule(message="rolling certification review needs this field"), RollingCertificationReviewJobIdLengthRule(max_length=64), RollingCertificationReviewTitleLengthRule(max_length=120)],
    )


class RollingCertificationReviewStore(Protocol):
    """Keeps rolling certification reviews by code."""

    def find(self, code: str) -> RollingCertificationReview | None: ...

    def save(self, item: RollingCertificationReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCertificationReview]: ...


@dataclass
class MemoryRollingCertificationReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCertificationReview]
    order: list[str]

    def find(self, code: str) -> RollingCertificationReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCertificationReview) -> None:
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

    def list(self) -> list[RollingCertificationReview]:
        out: list[RollingCertificationReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_certification_review_store() -> RollingCertificationReviewStore:
    return MemoryRollingCertificationReviewStore(items={}, order=[])


@dataclass
class CachedRollingCertificationReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCertificationReviewStore
    entries: dict[str, RollingCertificationReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCertificationReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCertificationReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCertificationReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCertificationReview]:
        return self.inner.list()


def new_cached_rolling_certification_review_store(
    inner: MemoryRollingCertificationReviewStore,
    ttl: int,
    clock: Clock,
) -> RollingCertificationReviewStore:
    return CachedRollingCertificationReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingCertificationReviewQuery:
    """Selects rolling certification reviews. Empty fields match all."""

    category: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCertificationReview) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCertificationReview]) -> list[RollingCertificationReview]:
        matched: list[RollingCertificationReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_certification_reviews(
    store: RollingCertificationReviewStore,
    query: RollingCertificationReviewQuery,
) -> list[RollingCertificationReview]:
    return query.apply(store.list())


class RollingCertificationReviewModifier(Protocol):
    """One step of the rolling certification review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCertificationReview, value: float) -> float: ...


@dataclass
class RollingCertificationReviewPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: RollingCertificationReview, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class CapRollingCertificationReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingCertificationReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingCertificationReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingCertificationReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRollingCertificationReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingCertificationReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRollingCertificationReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingCertificationReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryRollingCertificationReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: RollingCertificationReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingCertificationReviewEngine:
    """Runs the rolling certification review steps in order and keeps a trace of each."""

    steps: list[RollingCertificationReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingCertificationReview) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingCertificationReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_certification_review_engine() -> RollingCertificationReviewEngine:
    return RollingCertificationReviewEngine(
        steps=[RollingCertificationReviewPriorityOffsetAdjuster(weight=1.93), CapRollingCertificationReviewAdjuster(cap=36406.0), RoundingRollingCertificationReviewAdjuster(step=5.0), MinimumRollingCertificationReviewAdjuster(minimum=20.6), PercentRollingCertificationReviewAdjuster(percent=1.1), CategoryRollingCertificationReviewAdjuster(factors={"south": 0.78})],
        trace=[],
        floor=3.8,
        ceiling=88946.0,
    )


@dataclass
class RollingCertificationReviewWorkflow:
    """Moves rolling certification reviews through their life cycle and keeps a journal of what it did."""

    store: RollingCertificationReviewStore
    validator: RollingCertificationReviewValidator
    clock: Clock
    journal: list[str]
    engine: RollingCertificationReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling certification review {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingCertificationReviewStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling certification review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingCertificationReviewStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling certification review {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_certification_review_workflow(
    store: RollingCertificationReviewStore,
    clock: Clock,
) -> RollingCertificationReviewWorkflow:
    return RollingCertificationReviewWorkflow(
        store=store,
        validator=default_rolling_certification_review_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_certification_review_engine(),
    )


def merge_rolling_certification_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rolling_certification_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-certification-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_certification_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
