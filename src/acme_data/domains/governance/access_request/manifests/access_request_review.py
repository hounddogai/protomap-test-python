"""Access request reviews: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AccessRequestReviewStatus(StrEnum):
    """Where a access request review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AccessRequestReview:
    """A access request review. Its code is unique within a tenant."""

    code: str
    name: str
    model_id: str
    schema_version: int
    accuracy: float
    channel: str
    timezone: str
    minimum: float
    cost: float
    column: str
    status: AccessRequestReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestReviewStatus) -> bool:
        match self.status:
            case AccessRequestReviewStatus.NEW:
                return next_ == AccessRequestReviewStatus.QUEUED or next_ == AccessRequestReviewStatus.DONE
            case AccessRequestReviewStatus.QUEUED:
                match next_:
                    case AccessRequestReviewStatus.FAILED:
                        return True
                return False
            case AccessRequestReviewStatus.RUNNING:
                match next_:
                    case AccessRequestReviewStatus.DONE | AccessRequestReviewStatus.FAILED:
                        return True
                return False
            case AccessRequestReviewStatus.DONE:
                return next_ == AccessRequestReviewStatus.FAILED
        return False

    def move_to(self, next_: AccessRequestReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(self.cost - self.accuracy, 2)

    def copy(self) -> AccessRequestReview:
        return AccessRequestReview(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            schema_version=self.schema_version,
            accuracy=self.accuracy,
            channel=self.channel,
            timezone=self.timezone,
            minimum=self.minimum,
            cost=self.cost,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_access_request_review(code: str, name: str) -> AccessRequestReview:
    """Starts a access request review in status new."""
    return AccessRequestReview(
        code=code,
        name=name,
        model_id="",
        schema_version=0,
        accuracy=0.0,
        channel="",
        timezone="",
        minimum=0.0,
        cost=0.0,
        column="",
        status=AccessRequestReviewStatus.NEW,
    )


class AccessRequestReviewRule(Protocol):
    """A rule a access request review must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestReview) -> list[str]: ...


@dataclass
class AccessRequestReviewAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: AccessRequestReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is missing"]
        return []


@dataclass
class AccessRequestReviewCostRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestReview) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestReviewMinimumRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestReview) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestReviewRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestReviewRequiredChannelRule:
    message: str

    def check(self, item: AccessRequestReview) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestReviewRequiredModelIdRule:
    message: str

    def check(self, item: AccessRequestReview) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestReviewValidator:
    """Runs every rule of a access request review."""

    rules: list[AccessRequestReviewRule]

    def validate(self, item: AccessRequestReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_review_validator() -> AccessRequestReviewValidator:
    return AccessRequestReviewValidator(
        rules=[AccessRequestReviewAllowedTimezoneRule(allowed=["legacy", "adaptive", "tiered"]), AccessRequestReviewCostRangeRule(min=7.3, max=3687.5), AccessRequestReviewMinimumRangeRule(min=4.9, max=4724.1), AccessRequestReviewRequiredCodeRule(message="access request review needs this field"), AccessRequestReviewRequiredChannelRule(message="access request review needs this field"), AccessRequestReviewRequiredModelIdRule(message="access request review needs a value")],
    )


class AccessRequestReviewStore(Protocol):
    """Keeps access request reviews by code."""

    def find(self, code: str) -> AccessRequestReview | None: ...

    def save(self, item: AccessRequestReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestReview]: ...


@dataclass
class MemoryAccessRequestReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestReview]
    order: list[str]

    def find(self, code: str) -> AccessRequestReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestReview) -> None:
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

    def list(self) -> list[AccessRequestReview]:
        out: list[AccessRequestReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_review_store() -> AccessRequestReviewStore:
    return MemoryAccessRequestReviewStore(items={}, order=[])


@dataclass
class CachedAccessRequestReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestReviewStore
    entries: dict[str, AccessRequestReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestReview]:
        return self.inner.list()


def new_cached_access_request_review_store(
    inner: MemoryAccessRequestReviewStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestReviewStore:
    return CachedAccessRequestReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestReviewQuery:
    """Selects access request reviews. Empty fields match all."""

    channel: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestReview) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestReview]) -> list[AccessRequestReview]:
        matched: list[AccessRequestReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_reviews(
    store: AccessRequestReviewStore,
    query: AccessRequestReviewQuery,
) -> list[AccessRequestReview]:
    return query.apply(store.list())


class AccessRequestReviewFactor(Protocol):
    """One step of the access request review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestReview, value: float) -> float: ...


@dataclass
class RoundingAccessRequestReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAccessRequestReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelAccessRequestReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: AccessRequestReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumAccessRequestReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAccessRequestReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AccessRequestReviewEngine:
    """Runs the access request review steps in order and keeps a trace of each."""

    steps: list[AccessRequestReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AccessRequestReview) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[AccessRequestReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_access_request_review_engine(flags: Registry) -> AccessRequestReviewEngine:
    return AccessRequestReviewEngine(
        steps=[RoundingAccessRequestReviewAdjuster(step=0.1), FlaggedAccessRequestReviewAdjuster(flags=flags, flag="access-request-review-tiered", percent=-6.6), ChannelAccessRequestReviewAdjuster(factors={"north": 1.4, "retail": 0.85}), MinimumAccessRequestReviewAdjuster(minimum=26.5), PercentAccessRequestReviewAdjuster(percent=-6.1)],
        trace=[],
        floor=1.2,
        ceiling=52393.7,
    )


@dataclass
class AccessRequestReviewCoordinator:
    """Moves access request reviews through their life cycle and keeps a journal of what it did."""

    store: AccessRequestReviewStore
    validator: AccessRequestReviewValidator
    clock: Clock
    journal: list[str]
    engine: AccessRequestReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request review {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestReviewStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestReviewStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request review {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_access_request_review_coordinator(
    store: AccessRequestReviewStore,
    clock: Clock,
    flags: Registry,
) -> AccessRequestReviewCoordinator:
    return AccessRequestReviewCoordinator(
        store=store,
        validator=default_access_request_review_validator(),
        clock=clock,
        journal=[],
        engine=default_access_request_review_engine(flags),
    )


def access_request_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_access_request_review_code(code: str) -> str:
    """Puts a access request review code in its canonical ARR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARR-"):
        return clean
    return f"ARR-{clean.replace(' ', '-')}"


def classify_access_request_review(score: float) -> str:
    """Names the band a access request review score falls in."""
    if score < 22.8:
        return "watch"
    if score < 34.1:
        return "elevated"
    if score < 50.1:
        return "high"
    return "minimal"


def merge_access_request_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
