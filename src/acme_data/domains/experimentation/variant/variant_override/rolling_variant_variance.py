"""Rolling variant variances: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingVariantVarianceStatus(StrEnum):
    """Where a rolling variant variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingVariantVariance:
    """A rolling variant variance. Its code is unique within a tenant."""

    code: str
    label: str
    window_days: int
    job_id: str
    category: str
    created_at: int
    channel: str
    reviewer: str
    ceiling: float
    phone: str
    status: RollingVariantVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingVariantVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingVariantVarianceStatus) -> bool:
        match self.status:
            case RollingVariantVarianceStatus.PROPOSED:
                match next_:
                    case RollingVariantVarianceStatus.REJECTED | RollingVariantVarianceStatus.WITHDRAWN:
                        return True
                return False
            case RollingVariantVarianceStatus.APPROVED:
                return next_ == RollingVariantVarianceStatus.REJECTED
            case RollingVariantVarianceStatus.REJECTED:
                return next_ == RollingVariantVarianceStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingVariantVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling variant variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.window_days) - float(self.created_at), 2)

    def copy(self) -> RollingVariantVariance:
        return RollingVariantVariance(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            job_id=self.job_id,
            category=self.category,
            created_at=self.created_at,
            channel=self.channel,
            reviewer=self.reviewer,
            ceiling=self.ceiling,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_variant_variance(code: str, label: str) -> RollingVariantVariance:
    """Starts a rolling variant variance in status proposed."""
    return RollingVariantVariance(
        code=code,
        label=label,
        window_days=0,
        job_id="",
        category="",
        created_at=0,
        channel="",
        reviewer="",
        ceiling=0.0,
        phone="",
        status=RollingVariantVarianceStatus.PROPOSED,
    )


class RollingVariantVarianceRule(Protocol):
    """A rule a rolling variant variance must pass. Check returns its problems, or none."""

    def check(self, item: RollingVariantVariance) -> list[str]: ...


@dataclass
class RollingVariantVarianceWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RollingVariantVariance) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class RollingVariantVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingVariantVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class RollingVariantVarianceJobIdLengthRule:
    max_length: int

    def check(self, item: RollingVariantVariance) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingVariantVarianceRequiredCategoryRule:
    message: str

    def check(self, item: RollingVariantVariance) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingVariantVarianceCodePrefixRule:
    prefix: str

    def check(self, item: RollingVariantVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingVariantVarianceRequiredCodeRule:
    message: str

    def check(self, item: RollingVariantVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingVariantVarianceValidator:
    """Runs every rule of a rolling variant variance."""

    rules: list[RollingVariantVarianceRule]

    def validate(self, item: RollingVariantVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingVariantVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingVariantVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_variant_variance_validator() -> RollingVariantVarianceValidator:
    return RollingVariantVarianceValidator(
        rules=[RollingVariantVarianceWindowDaysRangeRule(min=32, max=64), RollingVariantVarianceAllowedCodeRule(allowed=[]), RollingVariantVarianceJobIdLengthRule(max_length=16), RollingVariantVarianceRequiredCategoryRule(message="rolling variant variance needs this field"), RollingVariantVarianceCodePrefixRule(prefix="OPS"), RollingVariantVarianceRequiredCodeRule(message="rolling variant variance needs a value")],
    )


class RollingVariantVarianceStore(Protocol):
    """Keeps rolling variant variances by code."""

    def find(self, code: str) -> RollingVariantVariance | None: ...

    def save(self, item: RollingVariantVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingVariantVariance]: ...


@dataclass
class MemoryRollingVariantVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingVariantVariance]
    order: list[str]

    def find(self, code: str) -> RollingVariantVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingVariantVariance) -> None:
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

    def list(self) -> list[RollingVariantVariance]:
        out: list[RollingVariantVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_variant_variance_store() -> RollingVariantVarianceStore:
    return MemoryRollingVariantVarianceStore(items={}, order=[])


@dataclass
class CachedRollingVariantVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingVariantVarianceStore
    entries: dict[str, RollingVariantVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingVariantVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingVariantVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingVariantVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingVariantVariance]:
        return self.inner.list()


def new_cached_rolling_variant_variance_store(
    inner: MemoryRollingVariantVarianceStore,
    ttl: int,
    clock: Clock,
) -> RollingVariantVarianceStore:
    return CachedRollingVariantVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingVariantVarianceQuery:
    """Selects rolling variant variances. Empty fields match all."""

    category: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingVariantVariance) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingVariantVariance]) -> list[RollingVariantVariance]:
        matched: list[RollingVariantVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_variant_variances(
    store: RollingVariantVarianceStore,
    query: RollingVariantVarianceQuery,
) -> list[RollingVariantVariance]:
    return query.apply(store.list())


class RollingVariantVarianceFactor(Protocol):
    """One step of the rolling variant variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingVariantVariance, value: float) -> float: ...


@dataclass
class PercentRollingVariantVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingVariantVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingVariantVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingVariantVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollingVariantVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingVariantVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryRollingVariantVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: RollingVariantVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingVariantVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingVariantVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingVariantVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingVariantVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingVariantVarianceEngine:
    """Runs the rolling variant variance steps in order and keeps a trace of each."""

    steps: list[RollingVariantVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingVariantVariance) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[RollingVariantVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_variant_variance_engine() -> RollingVariantVarianceEngine:
    return RollingVariantVarianceEngine(
        steps=[PercentRollingVariantVarianceAdjuster(percent=-19.9), RoundingRollingVariantVarianceAdjuster(step=0.05), CapRollingVariantVarianceAdjuster(cap=6785.0), CategoryRollingVariantVarianceAdjuster(factors={"retail": 0.99, "east": 0.99, "central": 1.06}), TieredRollingVariantVarianceAdjuster(bounds=[1086.0, 4426.0], rates=[0.92, 0.82]), MinimumRollingVariantVarianceAdjuster(minimum=25.0)],
        trace=[],
        floor=3.2,
        ceiling=9695.5,
    )


@dataclass
class RollingVariantVarianceDesk:
    """Moves rolling variant variances through their life cycle and keeps a journal of what it did."""

    store: RollingVariantVarianceStore
    validator: RollingVariantVarianceValidator
    clock: Clock
    journal: list[str]
    engine: RollingVariantVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling variant variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingVariantVarianceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling variant variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingVariantVarianceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling variant variance {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_variant_variance_desk(
    store: RollingVariantVarianceStore,
    clock: Clock,
) -> RollingVariantVarianceDesk:
    return RollingVariantVarianceDesk(
        store=store,
        validator=default_rolling_variant_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_variant_variance_engine(),
    )


def probe_rolling_variant_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-variant-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_variant_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_variant_variance_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
