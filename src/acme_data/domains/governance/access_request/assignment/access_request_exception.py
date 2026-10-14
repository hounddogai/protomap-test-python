"""Access request exceptions: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.manifests.access_request_review import (
    AccessRequestReview,
    access_request_review_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestExceptionStatus(StrEnum):
    """Where a access request exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AccessRequestException:
    """A access request exception as the access request team keeps it."""

    code: str
    name: str
    owner_id: str
    column: str
    row_count: int
    job_id: str
    quantity: int
    floor_value: float
    discount: float
    status: AccessRequestExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestExceptionStatus) -> bool:
        match self.status:
            case AccessRequestExceptionStatus.IDLE:
                match next_:
                    case AccessRequestExceptionStatus.DRAINING:
                        return True
                return False
            case AccessRequestExceptionStatus.WARMING:
                return next_ == AccessRequestExceptionStatus.READY or next_ == AccessRequestExceptionStatus.DRAINING
            case AccessRequestExceptionStatus.READY:
                match next_:
                    case AccessRequestExceptionStatus.DRAINING:
                        return True
                return False
            case AccessRequestExceptionStatus.DRAINING:
                match next_:
                    case AccessRequestExceptionStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'access request exception'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.row_count) * self.discount, 2)

    def copy(self) -> AccessRequestException:
        return AccessRequestException(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            column=self.column,
            row_count=self.row_count,
            job_id=self.job_id,
            quantity=self.quantity,
            floor_value=self.floor_value,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_access_request_exception(code: str, name: str) -> AccessRequestException:
    """Starts a access request exception in status idle."""
    return AccessRequestException(
        code=code,
        name=name,
        owner_id="",
        column="",
        row_count=0,
        job_id="",
        quantity=0,
        floor_value=0.0,
        discount=0.0,
        status=AccessRequestExceptionStatus.IDLE,
    )


class AccessRequestExceptionRule(Protocol):
    """A rule a access request exception must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestException) -> list[str]: ...


@dataclass
class AccessRequestExceptionRowCountRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestException) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestExceptionOwnerIdLengthRule:
    max_length: int

    def check(self, item: AccessRequestException) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestExceptionNameLengthRule:
    max_length: int

    def check(self, item: AccessRequestException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestExceptionQuantityRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestException) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestExceptionDiscountRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestException) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestExceptionRequiredNameRule:
    message: str

    def check(self, item: AccessRequestException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestExceptionValidator:
    """Runs every rule of a access request exception."""

    rules: list[AccessRequestExceptionRule]

    def validate(self, item: AccessRequestException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_exception_validator() -> AccessRequestExceptionValidator:
    return AccessRequestExceptionValidator(
        rules=[AccessRequestExceptionRowCountRangeRule(min=16, max=120), AccessRequestExceptionOwnerIdLengthRule(max_length=1000), AccessRequestExceptionNameLengthRule(max_length=86400), AccessRequestExceptionQuantityRangeRule(min=16, max=64), AccessRequestExceptionDiscountRangeRule(min=4.9, max=2290.9), AccessRequestExceptionRequiredNameRule(message="access request exception needs a value")],
    )


class AccessRequestExceptionStore(Protocol):
    """Keeps access request exceptions by code."""

    def find(self, code: str) -> AccessRequestException | None: ...

    def save(self, item: AccessRequestException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestException]: ...


@dataclass
class MemoryAccessRequestExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestException]
    order: list[str]

    def find(self, code: str) -> AccessRequestException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestException) -> None:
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

    def list(self) -> list[AccessRequestException]:
        out: list[AccessRequestException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_exception_store() -> AccessRequestExceptionStore:
    return MemoryAccessRequestExceptionStore(items={}, order=[])


@dataclass
class CachedAccessRequestExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestExceptionStore
    entries: dict[str, AccessRequestException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestException]:
        return self.inner.list()


def new_cached_access_request_exception_store(
    inner: MemoryAccessRequestExceptionStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestExceptionStore:
    return CachedAccessRequestExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestExceptionQuery:
    """Selects access request exceptions. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestException]) -> list[AccessRequestException]:
        matched: list[AccessRequestException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_exceptions(
    store: AccessRequestExceptionStore,
    query: AccessRequestExceptionQuery,
) -> list[AccessRequestException]:
    return query.apply(store.list())


class AccessRequestExceptionStep(Protocol):
    """One step of the access request exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestException, value: float) -> float: ...


@dataclass
class CapAccessRequestExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAccessRequestExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AccessRequestExceptionRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: AccessRequestException, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class NameAccessRequestExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AccessRequestException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumAccessRequestExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAccessRequestExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AccessRequestExceptionEngine:
    """Runs the access request exception steps in order and keeps a trace of each."""

    steps: list[AccessRequestExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AccessRequestException) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[AccessRequestException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_access_request_exception_engine(flags: Registry) -> AccessRequestExceptionEngine:
    return AccessRequestExceptionEngine(
        steps=[CapAccessRequestExceptionAdjuster(cap=5846.0), FlaggedAccessRequestExceptionAdjuster(flags=flags, flag="access-request-exception-fallback", percent=-5.4), AccessRequestExceptionRowCountOffsetAdjuster(weight=0.57), NameAccessRequestExceptionAdjuster(factors={"north": 1.07}), MinimumAccessRequestExceptionAdjuster(minimum=38.9), TieredAccessRequestExceptionAdjuster(bounds=[2925.0, 3840.0, 7049.0], rates=[0.9, 1.15, 0.97])],
        trace=[],
        floor=1.7,
        ceiling=67118.8,
    )


@dataclass
class AccessRequestExceptionReport:
    """Totals of access request exceptions by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_access_request_exception_report(
    title: str,
    items: list[AccessRequestException],
    clock: Clock,
) -> AccessRequestExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestExceptionWorkflow:
    """Moves access request exceptions through their life cycle and keeps a journal of what it did."""

    store: AccessRequestExceptionStore
    validator: AccessRequestExceptionValidator
    clock: Clock
    journal: list[str]
    engine: AccessRequestExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestExceptionStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestExceptionStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request exception {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_access_request_exception_workflow(
    store: AccessRequestExceptionStore,
    clock: Clock,
    flags: Registry,
) -> AccessRequestExceptionWorkflow:
    return AccessRequestExceptionWorkflow(
        store=store,
        validator=default_access_request_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_access_request_exception_engine(flags),
    )


def access_request_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57352.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57352.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_access_request_exception(score: float) -> str:
    """Names the band a access request exception score falls in."""
    if score < 8.2:
        return "watch"
    if score < 15.8:
        return "medium"
    if score < 95.3:
        return "critical"
    return "high"


def access_request_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_access_request_reviews_for_exception(items: list[AccessRequestReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_access_request_exceptions_from_review(items: list[AccessRequestReview]) -> list[AccessRequestException]:
    out: list[AccessRequestException] = []
    for item in items:
        derived = new_access_request_exception(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_access_request_exception(item: AccessRequestException) -> str:
    return access_request_review_bucket(item.adjusted_total())
