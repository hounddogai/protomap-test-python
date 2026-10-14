"""Lenient query plan digests: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientQueryPlanDigestStatus(StrEnum):
    """Where a lenient query plan digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientQueryPlanDigest:
    """A lenient query plan digest as the query plan team keeps it."""

    code: str
    label: str
    region: str
    category: str
    weight: float
    status: LenientQueryPlanDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientQueryPlanDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientQueryPlanDigestStatus) -> bool:
        match self.status:
            case LenientQueryPlanDigestStatus.REQUESTED:
                return next_ == LenientQueryPlanDigestStatus.GRANTED or next_ == LenientQueryPlanDigestStatus.EXPIRED
            case LenientQueryPlanDigestStatus.GRANTED:
                match next_:
                    case LenientQueryPlanDigestStatus.EXPIRED:
                        return True
                return False
            case LenientQueryPlanDigestStatus.REVOKED:
                match next_:
                    case LenientQueryPlanDigestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientQueryPlanDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient query plan digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient query plan digest'} {self.code}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> LenientQueryPlanDigest:
        return LenientQueryPlanDigest(
            code=self.code,
            label=self.label,
            region=self.region,
            category=self.category,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_query_plan_digest(code: str, label: str) -> LenientQueryPlanDigest:
    """Starts a lenient query plan digest in status requested."""
    return LenientQueryPlanDigest(
        code=code,
        label=label,
        region="",
        category="",
        weight=0.0,
        status=LenientQueryPlanDigestStatus.REQUESTED,
    )


class LenientQueryPlanDigestRule(Protocol):
    """A rule a lenient query plan digest must pass. Check returns its problems, or none."""

    def check(self, item: LenientQueryPlanDigest) -> list[str]: ...


@dataclass
class LenientQueryPlanDigestRequiredLabelRule:
    message: str

    def check(self, item: LenientQueryPlanDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientQueryPlanDigestCategoryLengthRule:
    max_length: int

    def check(self, item: LenientQueryPlanDigest) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientQueryPlanDigestWeightRangeRule:
    min: float
    max: float

    def check(self, item: LenientQueryPlanDigest) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class LenientQueryPlanDigestValidator:
    """Runs every rule of a lenient query plan digest."""

    rules: list[LenientQueryPlanDigestRule]

    def validate(self, item: LenientQueryPlanDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientQueryPlanDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientQueryPlanDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_query_plan_digest_validator() -> LenientQueryPlanDigestValidator:
    return LenientQueryPlanDigestValidator(
        rules=[LenientQueryPlanDigestRequiredLabelRule(message="lenient query plan digest needs this field"), LenientQueryPlanDigestCategoryLengthRule(max_length=16), LenientQueryPlanDigestWeightRangeRule(min=0.8, max=3367.2)],
    )


class LenientQueryPlanDigestStore(Protocol):
    """Keeps lenient query plan digests by code."""

    def find(self, code: str) -> LenientQueryPlanDigest | None: ...

    def save(self, item: LenientQueryPlanDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientQueryPlanDigest]: ...


@dataclass
class MemoryLenientQueryPlanDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientQueryPlanDigest]
    order: list[str]

    def find(self, code: str) -> LenientQueryPlanDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientQueryPlanDigest) -> None:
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

    def list(self) -> list[LenientQueryPlanDigest]:
        out: list[LenientQueryPlanDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_query_plan_digest_store() -> LenientQueryPlanDigestStore:
    return MemoryLenientQueryPlanDigestStore(items={}, order=[])


@dataclass
class CachedLenientQueryPlanDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientQueryPlanDigestStore
    entries: dict[str, LenientQueryPlanDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientQueryPlanDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientQueryPlanDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientQueryPlanDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientQueryPlanDigest]:
        return self.inner.list()


def new_cached_lenient_query_plan_digest_store(
    inner: MemoryLenientQueryPlanDigestStore,
    ttl: int,
    clock: Clock,
) -> LenientQueryPlanDigestStore:
    return CachedLenientQueryPlanDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientQueryPlanDigestQuery:
    """Selects lenient query plan digests. Empty fields match all."""

    region: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientQueryPlanDigest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientQueryPlanDigest]) -> list[LenientQueryPlanDigest]:
        matched: list[LenientQueryPlanDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_query_plan_digests(
    store: LenientQueryPlanDigestStore,
    query: LenientQueryPlanDigestQuery,
) -> list[LenientQueryPlanDigest]:
    return query.apply(store.list())


class LenientQueryPlanDigestAdjuster(Protocol):
    """One step of the lenient query plan digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientQueryPlanDigest, value: float) -> float: ...


@dataclass
class PercentLenientQueryPlanDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientQueryPlanDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientQueryPlanDigestWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: LenientQueryPlanDigest, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class RoundingLenientQueryPlanDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientQueryPlanDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLenientQueryPlanDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientQueryPlanDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientQueryPlanDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientQueryPlanDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientQueryPlanDigestEngine:
    """Runs the lenient query plan digest steps in order and keeps a trace of each."""

    steps: list[LenientQueryPlanDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientQueryPlanDigest) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[LenientQueryPlanDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_query_plan_digest_engine(flags: Registry) -> LenientQueryPlanDigestEngine:
    return LenientQueryPlanDigestEngine(
        steps=[PercentLenientQueryPlanDigestAdjuster(percent=9.9), LenientQueryPlanDigestWeightOffsetAdjuster(weight=0.31), RoundingLenientQueryPlanDigestAdjuster(step=5.0), FlaggedLenientQueryPlanDigestAdjuster(flags=flags, flag="lenient-query-plan-digest-primary", percent=3.1), MinimumLenientQueryPlanDigestAdjuster(minimum=28.3)],
        trace=[],
        floor=4.9,
        ceiling=2229.4,
    )


@dataclass
class LenientQueryPlanDigestView:
    """How screens and exports show a lenient query plan digest."""

    code_text: str
    label: str
    region_text: str
    category: str
    weight: str
    status_label: str


def to_lenient_query_plan_digest_view(item: LenientQueryPlanDigest) -> LenientQueryPlanDigestView:
    return LenientQueryPlanDigestView(
        code_text=truncate(item.code, 64),
        label=item.label,
        region_text=item.region,
        category=item.category,
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_query_plan_digest_views(items: list[LenientQueryPlanDigest]) -> list[LenientQueryPlanDigestView]:
    views: list[LenientQueryPlanDigestView] = []
    for item in items:
        views.append(to_lenient_query_plan_digest_view(item))
    return views


def sum_lenient_query_plan_digest_view(view: LenientQueryPlanDigestView) -> float:
    parsed_weight = float(view.weight)
    return parsed_weight


@dataclass
class LenientQueryPlanDigestWorkflow:
    """Moves lenient query plan digests through their life cycle and keeps a journal of what it did."""

    store: LenientQueryPlanDigestStore
    validator: LenientQueryPlanDigestValidator
    clock: Clock
    journal: list[str]
    engine: LenientQueryPlanDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient query plan digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientQueryPlanDigestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient query plan digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientQueryPlanDigestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient query plan digest {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_lenient_query_plan_digest_workflow(
    store: LenientQueryPlanDigestStore,
    clock: Clock,
    flags: Registry,
) -> LenientQueryPlanDigestWorkflow:
    return LenientQueryPlanDigestWorkflow(
        store=store,
        validator=default_lenient_query_plan_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_query_plan_digest_engine(flags),
    )


def probe_lenient_query_plan_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-query-plan-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_query_plan_digest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
