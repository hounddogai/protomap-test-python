"""Pending query plan bundles: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingQueryPlanBundleStatus(StrEnum):
    """Where a pending query plan bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingQueryPlanBundle:
    """A pending query plan bundle. Its code is unique within a tenant."""

    code: str
    label: str
    discount: float
    row_count: int
    owner_id: str
    limit: int
    attempts: int
    unit: str
    reviewer: str
    status: PendingQueryPlanBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryPlanBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingQueryPlanBundleStatus) -> bool:
        match self.status:
            case PendingQueryPlanBundleStatus.REQUESTED:
                match next_:
                    case PendingQueryPlanBundleStatus.REVOKED | PendingQueryPlanBundleStatus.EXPIRED:
                        return True
                return False
            case PendingQueryPlanBundleStatus.GRANTED:
                return next_ == PendingQueryPlanBundleStatus.REVOKED or next_ == PendingQueryPlanBundleStatus.EXPIRED
            case PendingQueryPlanBundleStatus.REVOKED:
                match next_:
                    case PendingQueryPlanBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingQueryPlanBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query plan bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending query plan bundle'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.limit) * float(self.attempts), 2)

    def copy(self) -> PendingQueryPlanBundle:
        return PendingQueryPlanBundle(
            code=self.code,
            label=self.label,
            discount=self.discount,
            row_count=self.row_count,
            owner_id=self.owner_id,
            limit=self.limit,
            attempts=self.attempts,
            unit=self.unit,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_query_plan_bundle(code: str, label: str) -> PendingQueryPlanBundle:
    """Starts a pending query plan bundle in status requested."""
    return PendingQueryPlanBundle(
        code=code,
        label=label,
        discount=0.0,
        row_count=0,
        owner_id="",
        limit=0,
        attempts=0,
        unit="",
        reviewer="",
        status=PendingQueryPlanBundleStatus.REQUESTED,
    )


class PendingQueryPlanBundleRule(Protocol):
    """A rule a pending query plan bundle must pass. Check returns its problems, or none."""

    def check(self, item: PendingQueryPlanBundle) -> list[str]: ...


@dataclass
class PendingQueryPlanBundleRequiredLabelRule:
    message: str

    def check(self, item: PendingQueryPlanBundle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanBundleRequiredCodeRule:
    message: str

    def check(self, item: PendingQueryPlanBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanBundleCodeLengthRule:
    max_length: int

    def check(self, item: PendingQueryPlanBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryPlanBundleLimitRangeRule:
    min: int
    max: int

    def check(self, item: PendingQueryPlanBundle) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PendingQueryPlanBundleValidator:
    """Runs every rule of a pending query plan bundle."""

    rules: list[PendingQueryPlanBundleRule]

    def validate(self, item: PendingQueryPlanBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingQueryPlanBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQueryPlanBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_query_plan_bundle_validator() -> PendingQueryPlanBundleValidator:
    return PendingQueryPlanBundleValidator(
        rules=[PendingQueryPlanBundleRequiredLabelRule(message="pending query plan bundle needs a value"), PendingQueryPlanBundleRequiredCodeRule(message="pending query plan bundle needs an entry"), PendingQueryPlanBundleCodeLengthRule(max_length=64), PendingQueryPlanBundleLimitRangeRule(min=64, max=86400)],
    )


class PendingQueryPlanBundleStore(Protocol):
    """Keeps pending query plan bundles by code."""

    def find(self, code: str) -> PendingQueryPlanBundle | None: ...

    def save(self, item: PendingQueryPlanBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryPlanBundle]: ...


@dataclass
class MemoryPendingQueryPlanBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryPlanBundle]
    order: list[str]

    def find(self, code: str) -> PendingQueryPlanBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryPlanBundle) -> None:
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

    def list(self) -> list[PendingQueryPlanBundle]:
        out: list[PendingQueryPlanBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_plan_bundle_store() -> PendingQueryPlanBundleStore:
    return MemoryPendingQueryPlanBundleStore(items={}, order=[])


@dataclass
class CachedPendingQueryPlanBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryPlanBundleStore
    entries: dict[str, PendingQueryPlanBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryPlanBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryPlanBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryPlanBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryPlanBundle]:
        return self.inner.list()


def new_cached_pending_query_plan_bundle_store(
    inner: MemoryPendingQueryPlanBundleStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryPlanBundleStore:
    return CachedPendingQueryPlanBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryPlanBundleQuery:
    """Selects pending query plan bundles. Empty fields match all."""

    unit: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryPlanBundle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryPlanBundle]) -> list[PendingQueryPlanBundle]:
        matched: list[PendingQueryPlanBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_plan_bundles(
    store: PendingQueryPlanBundleStore,
    query: PendingQueryPlanBundleQuery,
) -> list[PendingQueryPlanBundle]:
    return query.apply(store.list())


class PendingQueryPlanBundleAdjuster(Protocol):
    """One step of the pending query plan bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQueryPlanBundle, value: float) -> float: ...


@dataclass
class CapPendingQueryPlanBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingQueryPlanBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitPendingQueryPlanBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PendingQueryPlanBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingQueryPlanBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingQueryPlanBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingQueryPlanBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingQueryPlanBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingQueryPlanBundleEngine:
    """Runs the pending query plan bundle steps in order and keeps a trace of each."""

    steps: list[PendingQueryPlanBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingQueryPlanBundle) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[PendingQueryPlanBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_query_plan_bundle_engine(flags: Registry) -> PendingQueryPlanBundleEngine:
    return PendingQueryPlanBundleEngine(
        steps=[CapPendingQueryPlanBundleAdjuster(cap=11882.0), UnitPendingQueryPlanBundleAdjuster(factors={"retail": 1.0}), FlaggedPendingQueryPlanBundleAdjuster(flags=flags, flag="pending-query-plan-bundle-default", percent=8.9), MinimumPendingQueryPlanBundleAdjuster(minimum=46.9)],
        trace=[],
        floor=1.6,
        ceiling=8390.2,
    )


@dataclass
class PendingQueryPlanBundleCoordinator:
    """Moves pending query plan bundles through their life cycle and keeps a journal of what it did."""

    store: PendingQueryPlanBundleStore
    validator: PendingQueryPlanBundleValidator
    clock: Clock
    journal: list[str]
    engine: PendingQueryPlanBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingQueryPlanBundleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingQueryPlanBundleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan bundle {code} not found")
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


def new_pending_query_plan_bundle_coordinator(
    store: PendingQueryPlanBundleStore,
    clock: Clock,
    flags: Registry,
) -> PendingQueryPlanBundleCoordinator:
    return PendingQueryPlanBundleCoordinator(
        store=store,
        validator=default_pending_query_plan_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_query_plan_bundle_engine(flags),
    )


def classify_pending_query_plan_bundle(score: float) -> str:
    """Names the band a pending query plan bundle score falls in."""
    if score < 13.0:
        return "high"
    if score < 28.4:
        return "low"
    if score < 28.5:
        return "watch"
    if score < 48.4:
        return "medium"
    return "ok"


def merge_pending_query_plan_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_pending_query_plan_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-query-plan-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
