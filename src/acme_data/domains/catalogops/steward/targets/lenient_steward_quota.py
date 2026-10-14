"""Lenient steward quotas: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientStewardQuotaStatus(StrEnum):
    """Where a lenient steward quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientStewardQuota:
    """A lenient steward quota as the steward team keeps it."""

    code: str
    label: str
    revision: int
    updated_at: int
    sample_rate: float
    capacity: int
    feature_name: str
    model_id: str
    owner_id: str
    drift: float
    ceiling: float
    status: LenientStewardQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientStewardQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientStewardQuotaStatus) -> bool:
        match self.status:
            case LenientStewardQuotaStatus.PLANNED:
                match next_:
                    case LenientStewardQuotaStatus.SCHEDULED | LenientStewardQuotaStatus.CANCELLED:
                        return True
                return False
            case LenientStewardQuotaStatus.SCHEDULED:
                match next_:
                    case LenientStewardQuotaStatus.CANCELLED:
                        return True
                return False
            case LenientStewardQuotaStatus.IN_PROGRESS:
                return next_ == LenientStewardQuotaStatus.COMPLETED or next_ == LenientStewardQuotaStatus.CANCELLED
            case LenientStewardQuotaStatus.COMPLETED:
                match next_:
                    case LenientStewardQuotaStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientStewardQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient steward quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_total(self) -> float:
        return round(float(self.capacity) - self.ceiling, 2)

    def copy(self) -> LenientStewardQuota:
        return LenientStewardQuota(
            code=self.code,
            label=self.label,
            revision=self.revision,
            updated_at=self.updated_at,
            sample_rate=self.sample_rate,
            capacity=self.capacity,
            feature_name=self.feature_name,
            model_id=self.model_id,
            owner_id=self.owner_id,
            drift=self.drift,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_steward_quota(code: str, label: str) -> LenientStewardQuota:
    """Starts a lenient steward quota in status planned."""
    return LenientStewardQuota(
        code=code,
        label=label,
        revision=0,
        updated_at=0,
        sample_rate=0.0,
        capacity=0,
        feature_name="",
        model_id="",
        owner_id="",
        drift=0.0,
        ceiling=0.0,
        status=LenientStewardQuotaStatus.PLANNED,
    )


class LenientStewardQuotaRule(Protocol):
    """A rule a lenient steward quota must pass. Check returns its problems, or none."""

    def check(self, item: LenientStewardQuota) -> list[str]: ...


@dataclass
class LenientStewardQuotaAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: LenientStewardQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is out of range"]
        return []


@dataclass
class LenientStewardQuotaCodePrefixRule:
    prefix: str

    def check(self, item: LenientStewardQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientStewardQuotaLabelLengthRule:
    max_length: int

    def check(self, item: LenientStewardQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientStewardQuotaValidator:
    """Runs every rule of a lenient steward quota."""

    rules: list[LenientStewardQuotaRule]

    def validate(self, item: LenientStewardQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientStewardQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientStewardQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_steward_quota_validator() -> LenientStewardQuotaValidator:
    return LenientStewardQuotaValidator(
        rules=[LenientStewardQuotaAllowedModelIdRule(allowed=[]), LenientStewardQuotaCodePrefixRule(prefix="OPS"), LenientStewardQuotaLabelLengthRule(max_length=80)],
    )


class LenientStewardQuotaStore(Protocol):
    """Keeps lenient steward quotas by code."""

    def find(self, code: str) -> LenientStewardQuota | None: ...

    def save(self, item: LenientStewardQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientStewardQuota]: ...


@dataclass
class MemoryLenientStewardQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientStewardQuota]
    order: list[str]

    def find(self, code: str) -> LenientStewardQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientStewardQuota) -> None:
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

    def list(self) -> list[LenientStewardQuota]:
        out: list[LenientStewardQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_steward_quota_store() -> LenientStewardQuotaStore:
    return MemoryLenientStewardQuotaStore(items={}, order=[])


@dataclass
class CachedLenientStewardQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientStewardQuotaStore
    entries: dict[str, LenientStewardQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientStewardQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientStewardQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientStewardQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientStewardQuota]:
        return self.inner.list()


def new_cached_lenient_steward_quota_store(
    inner: MemoryLenientStewardQuotaStore,
    ttl: int,
    clock: Clock,
) -> LenientStewardQuotaStore:
    return CachedLenientStewardQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientStewardQuotaQuery:
    """Selects lenient steward quotas. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientStewardQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientStewardQuota]) -> list[LenientStewardQuota]:
        matched: list[LenientStewardQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_steward_quotas(
    store: LenientStewardQuotaStore,
    query: LenientStewardQuotaQuery,
) -> list[LenientStewardQuota]:
    return query.apply(store.list())


class LenientStewardQuotaAdjuster(Protocol):
    """One step of the lenient steward quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientStewardQuota, value: float) -> float: ...


@dataclass
class PercentLenientStewardQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientStewardQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientStewardQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientStewardQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLenientStewardQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientStewardQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientStewardQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientStewardQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientStewardQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientStewardQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientStewardQuotaEngine:
    """Runs the lenient steward quota steps in order and keeps a trace of each."""

    steps: list[LenientStewardQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientStewardQuota) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[LenientStewardQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_steward_quota_engine(flags: Registry) -> LenientStewardQuotaEngine:
    return LenientStewardQuotaEngine(
        steps=[PercentLenientStewardQuotaAdjuster(percent=-4.2), TieredLenientStewardQuotaAdjuster(bounds=[1244.0, 1472.0, 6762.0, 7328.0], rates=[1.11, 0.85, 1.11, 1.18]), FlaggedLenientStewardQuotaAdjuster(flags=flags, flag="lenient-steward-quota-weighted", percent=0.2), RoundingLenientStewardQuotaAdjuster(step=0.5), MinimumLenientStewardQuotaAdjuster(minimum=34.2)],
        trace=[],
        floor=2.6,
        ceiling=55288.0,
    )


@dataclass
class LenientStewardQuotaView:
    """How screens and exports show a lenient steward quota."""

    code: str
    label: str
    revision: str
    updated_at: str
    sample_rate: str
    capacity: str
    feature_name_text: str
    model_id: str
    owner_id: str
    drift_text: str
    ceiling: str
    status_label: str


def to_lenient_steward_quota_view(item: LenientStewardQuota) -> LenientStewardQuotaView:
    return LenientStewardQuotaView(
        code=item.code,
        label=item.label,
        revision=str(item.revision),
        updated_at=str(item.updated_at),
        sample_rate=format(item.sample_rate, ".2f"),
        capacity=str(item.capacity),
        feature_name_text=item.feature_name,
        model_id=item.model_id,
        owner_id=item.owner_id,
        drift_text=format(item.drift, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_steward_quota_views(items: list[LenientStewardQuota]) -> list[LenientStewardQuotaView]:
    views: list[LenientStewardQuotaView] = []
    for item in items:
        views.append(to_lenient_steward_quota_view(item))
    return views


def sum_lenient_steward_quota_view(view: LenientStewardQuotaView) -> float:
    parsed_revision = int(view.revision)
    parsed_updated_at = int(view.updated_at)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_revision) + float(parsed_updated_at) + parsed_sample_rate


@dataclass
class LenientStewardQuotaCoordinator:
    """Moves lenient steward quotas through their life cycle and keeps a journal of what it did."""

    store: LenientStewardQuotaStore
    validator: LenientStewardQuotaValidator
    clock: Clock
    journal: list[str]
    engine: LenientStewardQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient steward quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientStewardQuotaStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient steward quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientStewardQuotaStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient steward quota {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_lenient_steward_quota_coordinator(
    store: LenientStewardQuotaStore,
    clock: Clock,
    flags: Registry,
) -> LenientStewardQuotaCoordinator:
    return LenientStewardQuotaCoordinator(
        store=store,
        validator=default_lenient_steward_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_steward_quota_engine(flags),
    )


def probe_lenient_steward_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-steward-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_steward_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_steward_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
