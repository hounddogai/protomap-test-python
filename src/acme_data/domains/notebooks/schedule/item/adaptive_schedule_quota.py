"""Adaptive schedule quotas: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveScheduleQuotaStatus(StrEnum):
    """Where a adaptive schedule quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveScheduleQuota:
    """A adaptive schedule quota. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    starts_at: int
    quantity: int
    floor_value: float
    capacity: int
    margin: float
    cost: float
    checksum: str
    status: AdaptiveScheduleQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveScheduleQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveScheduleQuotaStatus) -> bool:
        match self.status:
            case AdaptiveScheduleQuotaStatus.NEW:
                match next_:
                    case AdaptiveScheduleQuotaStatus.QUEUED | AdaptiveScheduleQuotaStatus.RUNNING:
                        return True
                return False
            case AdaptiveScheduleQuotaStatus.QUEUED:
                match next_:
                    case AdaptiveScheduleQuotaStatus.FAILED:
                        return True
                return False
            case AdaptiveScheduleQuotaStatus.RUNNING:
                return next_ == AdaptiveScheduleQuotaStatus.FAILED
            case AdaptiveScheduleQuotaStatus.DONE:
                return next_ == AdaptiveScheduleQuotaStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveScheduleQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive schedule quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive schedule quota'} {self.code}"

    def projected_total(self) -> float:
        return round(self.score * float(self.starts_at), 2)

    def copy(self) -> AdaptiveScheduleQuota:
        return AdaptiveScheduleQuota(
            code=self.code,
            label=self.label,
            score=self.score,
            starts_at=self.starts_at,
            quantity=self.quantity,
            floor_value=self.floor_value,
            capacity=self.capacity,
            margin=self.margin,
            cost=self.cost,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_schedule_quota(code: str, label: str) -> AdaptiveScheduleQuota:
    """Starts a adaptive schedule quota in status new."""
    return AdaptiveScheduleQuota(
        code=code,
        label=label,
        score=0.0,
        starts_at=0,
        quantity=0,
        floor_value=0.0,
        capacity=0,
        margin=0.0,
        cost=0.0,
        checksum="",
        status=AdaptiveScheduleQuotaStatus.NEW,
    )


class AdaptiveScheduleQuotaRule(Protocol):
    """A rule a adaptive schedule quota must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveScheduleQuota) -> list[str]: ...


@dataclass
class AdaptiveScheduleQuotaCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveScheduleQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveScheduleQuotaScoreRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveScheduleQuota) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveScheduleQuotaStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveScheduleQuota) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveScheduleQuotaLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveScheduleQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveScheduleQuotaAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AdaptiveScheduleQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class AdaptiveScheduleQuotaValidator:
    """Runs every rule of a adaptive schedule quota."""

    rules: list[AdaptiveScheduleQuotaRule]

    def validate(self, item: AdaptiveScheduleQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveScheduleQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveScheduleQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_schedule_quota_validator() -> AdaptiveScheduleQuotaValidator:
    return AdaptiveScheduleQuotaValidator(
        rules=[AdaptiveScheduleQuotaCodeLengthRule(max_length=120), AdaptiveScheduleQuotaScoreRangeRule(min=3.1, max=3177.9), AdaptiveScheduleQuotaStartsAtRangeRule(min=120, max=255), AdaptiveScheduleQuotaLabelLengthRule(max_length=80), AdaptiveScheduleQuotaAllowedLabelRule(allowed=["regional"])],
    )


class AdaptiveScheduleQuotaStore(Protocol):
    """Keeps adaptive schedule quotas by code."""

    def find(self, code: str) -> AdaptiveScheduleQuota | None: ...

    def save(self, item: AdaptiveScheduleQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveScheduleQuota]: ...


@dataclass
class MemoryAdaptiveScheduleQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveScheduleQuota]
    order: list[str]

    def find(self, code: str) -> AdaptiveScheduleQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveScheduleQuota) -> None:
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

    def list(self) -> list[AdaptiveScheduleQuota]:
        out: list[AdaptiveScheduleQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_schedule_quota_store() -> AdaptiveScheduleQuotaStore:
    return MemoryAdaptiveScheduleQuotaStore(items={}, order=[])


@dataclass
class CachedAdaptiveScheduleQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveScheduleQuotaStore
    entries: dict[str, AdaptiveScheduleQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveScheduleQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveScheduleQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveScheduleQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveScheduleQuota]:
        return self.inner.list()


def new_cached_adaptive_schedule_quota_store(
    inner: MemoryAdaptiveScheduleQuotaStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveScheduleQuotaStore:
    return CachedAdaptiveScheduleQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveScheduleQuotaQuery:
    """Selects adaptive schedule quotas. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveScheduleQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveScheduleQuota]) -> list[AdaptiveScheduleQuota]:
        matched: list[AdaptiveScheduleQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_schedule_quotas(
    store: AdaptiveScheduleQuotaStore,
    query: AdaptiveScheduleQuotaQuery,
) -> list[AdaptiveScheduleQuota]:
    return query.apply(store.list())


class AdaptiveScheduleQuotaStep(Protocol):
    """One step of the adaptive schedule quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveScheduleQuota, value: float) -> float: ...


@dataclass
class LabelAdaptiveScheduleQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveScheduleQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveScheduleQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveScheduleQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveScheduleQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveScheduleQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAdaptiveScheduleQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveScheduleQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveScheduleQuotaEngine:
    """Runs the adaptive schedule quota steps in order and keeps a trace of each."""

    steps: list[AdaptiveScheduleQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveScheduleQuota) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[AdaptiveScheduleQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_schedule_quota_engine(flags: Registry) -> AdaptiveScheduleQuotaEngine:
    return AdaptiveScheduleQuotaEngine(
        steps=[LabelAdaptiveScheduleQuotaAdjuster(factors={"east": 1.19, "retail": 0.74}), CapAdaptiveScheduleQuotaAdjuster(cap=32101.0), TieredAdaptiveScheduleQuotaAdjuster(bounds=[800.0, 7486.0], rates=[1.15, 1.2]), FlaggedAdaptiveScheduleQuotaAdjuster(flags=flags, flag="adaptive-schedule-quota-tiered", percent=2.3)],
        trace=[],
        floor=2.3,
        ceiling=75911.9,
    )


@dataclass
class AdaptiveScheduleQuotaView:
    """How screens and exports show a adaptive schedule quota."""

    code_text: str
    label: str
    score_text: str
    starts_at: str
    quantity: str
    floor_value: str
    capacity_text: str
    margin: str
    cost: str
    checksum: str
    status_label: str


def to_adaptive_schedule_quota_view(item: AdaptiveScheduleQuota) -> AdaptiveScheduleQuotaView:
    return AdaptiveScheduleQuotaView(
        code_text=item.code,
        label=truncate(item.label, 40),
        score_text=format(item.score, ".2f"),
        starts_at=str(item.starts_at),
        quantity=str(item.quantity),
        floor_value=format(item.floor_value, ".2f"),
        capacity_text=str(item.capacity),
        margin=format(item.margin, ".2f"),
        cost=format(item.cost, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_schedule_quota_views(items: list[AdaptiveScheduleQuota]) -> list[AdaptiveScheduleQuotaView]:
    views: list[AdaptiveScheduleQuotaView] = []
    for item in items:
        views.append(to_adaptive_schedule_quota_view(item))
    return views


def sum_adaptive_schedule_quota_view(view: AdaptiveScheduleQuotaView) -> float:
    parsed_score = float(view.score_text)
    parsed_starts_at = int(view.starts_at)
    parsed_quantity = int(view.quantity)
    return parsed_score + float(parsed_starts_at) + float(parsed_quantity)


@dataclass
class AdaptiveScheduleQuotaDesk:
    """Moves adaptive schedule quotas through their life cycle and keeps a journal of what it did."""

    store: AdaptiveScheduleQuotaStore
    validator: AdaptiveScheduleQuotaValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveScheduleQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schedule quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveScheduleQuotaStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schedule quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveScheduleQuotaStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schedule quota {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_schedule_quota_desk(
    store: AdaptiveScheduleQuotaStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveScheduleQuotaDesk:
    return AdaptiveScheduleQuotaDesk(
        store=store,
        validator=default_adaptive_schedule_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_schedule_quota_engine(flags),
    )


def probe_adaptive_schedule_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-schedule-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_schedule_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_schedule_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def adaptive_schedule_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
