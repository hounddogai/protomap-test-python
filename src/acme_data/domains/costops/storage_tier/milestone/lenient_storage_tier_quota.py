"""Lenient storage tier quotas: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientStorageTierQuotaStatus(StrEnum):
    """Where a lenient storage tier quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientStorageTierQuota:
    """A lenient storage tier quota as the storage tier team keeps it."""

    code: str
    name: str
    grace_days: int
    column: str
    notes: str
    weight: float
    pinned: bool
    batch_size: int
    timezone: str
    locale: str
    budget: float
    status: LenientStorageTierQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientStorageTierQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientStorageTierQuotaStatus) -> bool:
        match self.status:
            case LenientStorageTierQuotaStatus.NEW:
                return next_ == LenientStorageTierQuotaStatus.RUNNING or next_ == LenientStorageTierQuotaStatus.FAILED
            case LenientStorageTierQuotaStatus.QUEUED:
                return next_ == LenientStorageTierQuotaStatus.RUNNING or next_ == LenientStorageTierQuotaStatus.DONE
            case LenientStorageTierQuotaStatus.RUNNING:
                match next_:
                    case LenientStorageTierQuotaStatus.DONE | LenientStorageTierQuotaStatus.FAILED:
                        return True
                return False
            case LenientStorageTierQuotaStatus.DONE:
                match next_:
                    case LenientStorageTierQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientStorageTierQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient storage tier quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient storage tier quota'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.batch_size) + float(self.grace_days), 2)

    def copy(self) -> LenientStorageTierQuota:
        return LenientStorageTierQuota(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            column=self.column,
            notes=self.notes,
            weight=self.weight,
            pinned=self.pinned,
            batch_size=self.batch_size,
            timezone=self.timezone,
            locale=self.locale,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_storage_tier_quota(code: str, name: str) -> LenientStorageTierQuota:
    """Starts a lenient storage tier quota in status new."""
    return LenientStorageTierQuota(
        code=code,
        name=name,
        grace_days=0,
        column="",
        notes="",
        weight=0.0,
        pinned=False,
        batch_size=0,
        timezone="",
        locale="",
        budget=0.0,
        status=LenientStorageTierQuotaStatus.NEW,
    )


class LenientStorageTierQuotaRule(Protocol):
    """A rule a lenient storage tier quota must pass. Check returns its problems, or none."""

    def check(self, item: LenientStorageTierQuota) -> list[str]: ...


@dataclass
class LenientStorageTierQuotaPinnedGuardRule:
    limit: int

    def check(self, item: LenientStorageTierQuota) -> list[str]:
        if item.pinned and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LenientStorageTierQuotaGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientStorageTierQuota) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientStorageTierQuotaWeightRangeRule:
    min: float
    max: float

    def check(self, item: LenientStorageTierQuota) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class LenientStorageTierQuotaRequiredColumnRule:
    message: str

    def check(self, item: LenientStorageTierQuota) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientStorageTierQuotaValidator:
    """Runs every rule of a lenient storage tier quota."""

    rules: list[LenientStorageTierQuotaRule]

    def validate(self, item: LenientStorageTierQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientStorageTierQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientStorageTierQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_storage_tier_quota_validator() -> LenientStorageTierQuotaValidator:
    return LenientStorageTierQuotaValidator(
        rules=[LenientStorageTierQuotaPinnedGuardRule(limit=16), LenientStorageTierQuotaGraceDaysRangeRule(min=16, max=86400), LenientStorageTierQuotaWeightRangeRule(min=0.4, max=4688.2), LenientStorageTierQuotaRequiredColumnRule(message="lenient storage tier quota needs an entry")],
    )


class LenientStorageTierQuotaStore(Protocol):
    """Keeps lenient storage tier quotas by code."""

    def find(self, code: str) -> LenientStorageTierQuota | None: ...

    def save(self, item: LenientStorageTierQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientStorageTierQuota]: ...


@dataclass
class MemoryLenientStorageTierQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientStorageTierQuota]
    order: list[str]

    def find(self, code: str) -> LenientStorageTierQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientStorageTierQuota) -> None:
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

    def list(self) -> list[LenientStorageTierQuota]:
        out: list[LenientStorageTierQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_storage_tier_quota_store() -> LenientStorageTierQuotaStore:
    return MemoryLenientStorageTierQuotaStore(items={}, order=[])


@dataclass
class CachedLenientStorageTierQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientStorageTierQuotaStore
    entries: dict[str, LenientStorageTierQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientStorageTierQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientStorageTierQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientStorageTierQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientStorageTierQuota]:
        return self.inner.list()


def new_cached_lenient_storage_tier_quota_store(
    inner: MemoryLenientStorageTierQuotaStore,
    ttl: int,
    clock: Clock,
) -> LenientStorageTierQuotaStore:
    return CachedLenientStorageTierQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientStorageTierQuotaQuery:
    """Selects lenient storage tier quotas. Empty fields match all."""

    locale: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientStorageTierQuota) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientStorageTierQuota]) -> list[LenientStorageTierQuota]:
        matched: list[LenientStorageTierQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_storage_tier_quotas(
    store: LenientStorageTierQuotaStore,
    query: LenientStorageTierQuotaQuery,
) -> list[LenientStorageTierQuota]:
    return query.apply(store.list())


class LenientStorageTierQuotaStep(Protocol):
    """One step of the lenient storage tier quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientStorageTierQuota, value: float) -> float: ...


@dataclass
class MinimumLenientStorageTierQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientStorageTierQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleLenientStorageTierQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: LenientStorageTierQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientStorageTierQuotaWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: LenientStorageTierQuota, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class RoundingLenientStorageTierQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientStorageTierQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientStorageTierQuotaEngine:
    """Runs the lenient storage tier quota steps in order and keeps a trace of each."""

    steps: list[LenientStorageTierQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientStorageTierQuota) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientStorageTierQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_storage_tier_quota_engine() -> LenientStorageTierQuotaEngine:
    return LenientStorageTierQuotaEngine(
        steps=[MinimumLenientStorageTierQuotaAdjuster(minimum=42.0), LocaleLenientStorageTierQuotaAdjuster(factors={"west": 0.7, "south": 1.24, "east": 1.27}), LenientStorageTierQuotaWeightOffsetAdjuster(weight=1.01), RoundingLenientStorageTierQuotaAdjuster(step=0.5)],
        trace=[],
        floor=4.6,
        ceiling=41797.2,
    )


@dataclass
class LenientStorageTierQuotaView:
    """How screens and exports show a lenient storage tier quota."""

    code: str
    name: str
    grace_days: str
    column: str
    notes: str
    weight: str
    pinned_text: str
    batch_size_text: str
    timezone: str
    locale: str
    budget: str
    status_label: str


def to_lenient_storage_tier_quota_view(item: LenientStorageTierQuota) -> LenientStorageTierQuotaView:
    return LenientStorageTierQuotaView(
        code=truncate(item.code, 64),
        name=item.name,
        grace_days=str(item.grace_days),
        column=item.column,
        notes=item.notes,
        weight=format(item.weight, ".2f"),
        pinned_text=f"{item.pinned}",
        batch_size_text=str(item.batch_size),
        timezone=truncate(item.timezone, 80),
        locale=truncate(item.locale, 64),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_storage_tier_quota_views(items: list[LenientStorageTierQuota]) -> list[LenientStorageTierQuotaView]:
    views: list[LenientStorageTierQuotaView] = []
    for item in items:
        views.append(to_lenient_storage_tier_quota_view(item))
    return views


def sum_lenient_storage_tier_quota_view(view: LenientStorageTierQuotaView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_weight = float(view.weight)
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_grace_days) + parsed_weight + float(parsed_batch_size)


@dataclass
class LenientStorageTierQuotaService:
    """Moves lenient storage tier quotas through their life cycle and keeps a journal of what it did."""

    store: LenientStorageTierQuotaStore
    validator: LenientStorageTierQuotaValidator
    clock: Clock
    journal: list[str]
    engine: LenientStorageTierQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient storage tier quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientStorageTierQuotaStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient storage tier quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientStorageTierQuotaStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient storage tier quota {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_lenient_storage_tier_quota_service(
    store: LenientStorageTierQuotaStore,
    clock: Clock,
) -> LenientStorageTierQuotaService:
    return LenientStorageTierQuotaService(
        store=store,
        validator=default_lenient_storage_tier_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_storage_tier_quota_engine(),
    )


def lenient_storage_tier_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92245.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92245.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_storage_tier_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-storage-tier-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_lenient_storage_tier_quota(score: float) -> str:
    """Names the band a lenient storage tier quota score falls in."""
    if score < 51.6:
        return "high"
    if score < 56.1:
        return "critical"
    if score < 69.9:
        return "minimal"
    if score < 70.2:
        return "low"
    return "watch"


def normalize_lenient_storage_tier_quota_code(code: str) -> str:
    """Puts a lenient storage tier quota code in its canonical LSTQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSTQ-"):
        return clean
    return f"LSTQ-{clean.replace(' ', '-')}"
