"""Access request plans: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class AccessRequestPlanStatus(StrEnum):
    """Where a access request plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AccessRequestPlan:
    """The record of a access request plan and its current status."""

    code: str
    name: str
    phone: str
    grace_days: int
    minimum: float
    bytes_scanned: int
    ends_at: int
    window_days: int
    checksum: str
    status: AccessRequestPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AccessRequestPlanStatus) -> bool:
        match self.status:
            case AccessRequestPlanStatus.PROPOSED:
                match next_:
                    case AccessRequestPlanStatus.WITHDRAWN:
                        return True
                return False
            case AccessRequestPlanStatus.APPROVED:
                match next_:
                    case AccessRequestPlanStatus.REJECTED:
                        return True
                return False
            case AccessRequestPlanStatus.REJECTED:
                match next_:
                    case AccessRequestPlanStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(float(self.grace_days) + float(self.ends_at), 2)

    def copy(self) -> AccessRequestPlan:
        return AccessRequestPlan(
            code=self.code,
            name=self.name,
            phone=self.phone,
            grace_days=self.grace_days,
            minimum=self.minimum,
            bytes_scanned=self.bytes_scanned,
            ends_at=self.ends_at,
            window_days=self.window_days,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_access_request_plan(code: str, name: str) -> AccessRequestPlan:
    """Starts a access request plan in status proposed."""
    return AccessRequestPlan(
        code=code,
        name=name,
        phone="",
        grace_days=0,
        minimum=0.0,
        bytes_scanned=0,
        ends_at=0,
        window_days=0,
        checksum="",
        status=AccessRequestPlanStatus.PROPOSED,
    )


class AccessRequestPlanRule(Protocol):
    """A rule a access request plan must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestPlan) -> list[str]: ...


@dataclass
class AccessRequestPlanBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestPlan) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestPlanRequiredChecksumRule:
    message: str

    def check(self, item: AccessRequestPlan) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestPlanGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestPlan) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestPlanPhoneLengthRule:
    max_length: int

    def check(self, item: AccessRequestPlan) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestPlanNameLengthRule:
    max_length: int

    def check(self, item: AccessRequestPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestPlanChecksumLengthRule:
    max_length: int

    def check(self, item: AccessRequestPlan) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestPlanValidator:
    """Runs every rule of a access request plan."""

    rules: list[AccessRequestPlanRule]

    def validate(self, item: AccessRequestPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_plan_validator() -> AccessRequestPlanValidator:
    return AccessRequestPlanValidator(
        rules=[AccessRequestPlanBytesScannedRangeRule(min=32, max=120), AccessRequestPlanRequiredChecksumRule(message="access request plan needs a value"), AccessRequestPlanGraceDaysRangeRule(min=32, max=255), AccessRequestPlanPhoneLengthRule(max_length=86400), AccessRequestPlanNameLengthRule(max_length=120), AccessRequestPlanChecksumLengthRule(max_length=64)],
    )


class AccessRequestPlanStore(Protocol):
    """Keeps access request plans by code."""

    def find(self, code: str) -> AccessRequestPlan | None: ...

    def save(self, item: AccessRequestPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestPlan]: ...


@dataclass
class MemoryAccessRequestPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestPlan]
    order: list[str]

    def find(self, code: str) -> AccessRequestPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestPlan) -> None:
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

    def list(self) -> list[AccessRequestPlan]:
        out: list[AccessRequestPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_plan_store() -> AccessRequestPlanStore:
    return MemoryAccessRequestPlanStore(items={}, order=[])


@dataclass
class CachedAccessRequestPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestPlanStore
    entries: dict[str, AccessRequestPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestPlan]:
        return self.inner.list()


def new_cached_access_request_plan_store(
    inner: MemoryAccessRequestPlanStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestPlanStore:
    return CachedAccessRequestPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AccessRequestPlanQuery:
    """Selects access request plans. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestPlan]) -> list[AccessRequestPlan]:
        matched: list[AccessRequestPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_plans(
    store: AccessRequestPlanStore,
    query: AccessRequestPlanQuery,
) -> list[AccessRequestPlan]:
    return query.apply(store.list())


class AccessRequestPlanFactor(Protocol):
    """One step of the access request plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestPlan, value: float) -> float: ...


@dataclass
class FlaggedAccessRequestPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAccessRequestPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AccessRequestPlanWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: AccessRequestPlan, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class NameAccessRequestPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AccessRequestPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAccessRequestPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAccessRequestPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AccessRequestPlanEngine:
    """Runs the access request plan steps in order and keeps a trace of each."""

    steps: list[AccessRequestPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AccessRequestPlan) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_access_request_plan_engine(flags: Registry) -> AccessRequestPlanEngine:
    return AccessRequestPlanEngine(
        steps=[FlaggedAccessRequestPlanAdjuster(flags=flags, flag="access-request-plan-seasonal", percent=-2.0), TieredAccessRequestPlanAdjuster(bounds=[205.0, 2677.0, 3655.0, 5204.0], rates=[0.8, 0.89, 1.08, 0.94]), AccessRequestPlanWindowDaysOffsetAdjuster(weight=1.03), NameAccessRequestPlanAdjuster(factors={"west": 0.98, "north": 1.05}), CapAccessRequestPlanAdjuster(cap=23859.0), PercentAccessRequestPlanAdjuster(percent=-6.0)],
        trace=[],
        floor=4.9,
        ceiling=38585.4,
    )


def access_request_plan_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_access_request_plan(score: float) -> str:
    """Names the band a access request plan score falls in."""
    if score < 10.3:
        return "high"
    if score < 44.6:
        return "minimal"
    if score < 47.7:
        return "watch"
    if score < 52.5:
        return "ok"
    return "low"


def access_request_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_access_request_plan_code(code: str) -> str:
    """Puts a access request plan code in its canonical ARP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARP-"):
        return clean
    return f"ARP-{clean.replace(' ', '-')}"
