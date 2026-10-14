"""Storage tier quotas: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StorageTierQuotaStatus(StrEnum):
    """Where a storage tier quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StorageTierQuota:
    """One storage tier quota, with what the planners need to act on it."""

    code: str
    label: str
    cost: float
    ceiling: float
    drift: float
    weight: float
    status: StorageTierQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StorageTierQuotaStatus) -> bool:
        match self.status:
            case StorageTierQuotaStatus.REQUESTED:
                return next_ == StorageTierQuotaStatus.GRANTED or next_ == StorageTierQuotaStatus.EXPIRED
            case StorageTierQuotaStatus.GRANTED:
                match next_:
                    case StorageTierQuotaStatus.EXPIRED:
                        return True
                return False
            case StorageTierQuotaStatus.REVOKED:
                match next_:
                    case StorageTierQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_total(self) -> float:
        return round(self.weight - self.drift, 2)

    def copy(self) -> StorageTierQuota:
        return StorageTierQuota(
            code=self.code,
            label=self.label,
            cost=self.cost,
            ceiling=self.ceiling,
            drift=self.drift,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_storage_tier_quota(code: str, label: str) -> StorageTierQuota:
    """Starts a storage tier quota in status requested."""
    return StorageTierQuota(
        code=code,
        label=label,
        cost=0.0,
        ceiling=0.0,
        drift=0.0,
        weight=0.0,
        status=StorageTierQuotaStatus.REQUESTED,
    )


class StorageTierQuotaRule(Protocol):
    """A rule a storage tier quota must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierQuota) -> list[str]: ...


@dataclass
class StorageTierQuotaCostRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierQuota) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierQuotaWeightRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierQuota) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierQuotaCeilingRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierQuota) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierQuotaAllowedLabelRule:
    allowed: list[str]

    def check(self, item: StorageTierQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class StorageTierQuotaRequiredCodeRule:
    message: str

    def check(self, item: StorageTierQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierQuotaValidator:
    """Runs every rule of a storage tier quota."""

    rules: list[StorageTierQuotaRule]

    def validate(self, item: StorageTierQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_quota_validator() -> StorageTierQuotaValidator:
    return StorageTierQuotaValidator(
        rules=[StorageTierQuotaCostRangeRule(min=4.8, max=1620.2), StorageTierQuotaWeightRangeRule(min=9.8, max=2989.4), StorageTierQuotaCeilingRangeRule(min=3.7, max=4683.1), StorageTierQuotaAllowedLabelRule(allowed=["fallback", "pending", "seasonal"]), StorageTierQuotaRequiredCodeRule(message="storage tier quota needs a value")],
    )


class StorageTierQuotaStore(Protocol):
    """Keeps storage tier quotas by code."""

    def find(self, code: str) -> StorageTierQuota | None: ...

    def save(self, item: StorageTierQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierQuota]: ...


@dataclass
class MemoryStorageTierQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierQuota]
    order: list[str]

    def find(self, code: str) -> StorageTierQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierQuota) -> None:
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

    def list(self) -> list[StorageTierQuota]:
        out: list[StorageTierQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_quota_store() -> StorageTierQuotaStore:
    return MemoryStorageTierQuotaStore(items={}, order=[])


@dataclass
class CachedStorageTierQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierQuotaStore
    entries: dict[str, StorageTierQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierQuota]:
        return self.inner.list()


def new_cached_storage_tier_quota_store(
    inner: MemoryStorageTierQuotaStore,
    ttl: int,
    clock: Clock,
) -> StorageTierQuotaStore:
    return CachedStorageTierQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierQuotaQuery:
    """Selects storage tier quotas. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierQuota]) -> list[StorageTierQuota]:
        matched: list[StorageTierQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_quotas(store: StorageTierQuotaStore, query: StorageTierQuotaQuery) -> list[StorageTierQuota]:
    return query.apply(store.list())


class StorageTierQuotaModifier(Protocol):
    """One step of the storage tier quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierQuota, value: float) -> float: ...


@dataclass
class RoundingStorageTierQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStorageTierQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStorageTierQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StorageTierQuotaEngine:
    """Runs the storage tier quota steps in order and keeps a trace of each."""

    steps: list[StorageTierQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StorageTierQuota) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_storage_tier_quota_engine(flags: Registry) -> StorageTierQuotaEngine:
    return StorageTierQuotaEngine(
        steps=[RoundingStorageTierQuotaAdjuster(step=0.05), FlaggedStorageTierQuotaAdjuster(flags=flags, flag="storage-tier-quota-scheduled", percent=4.5), CapStorageTierQuotaAdjuster(cap=46865.0)],
        trace=[],
        floor=3.3,
        ceiling=79608.2,
    )


@dataclass
class StorageTierQuotaView:
    """How screens and exports show a storage tier quota."""

    code: str
    label_text: str
    cost: str
    ceiling: str
    drift_text: str
    weight: str
    status_label: str


def to_storage_tier_quota_view(item: StorageTierQuota) -> StorageTierQuotaView:
    return StorageTierQuotaView(
        code=item.code,
        label_text=item.label,
        cost=format(item.cost, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        drift_text=format(item.drift, ".2f"),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_quota_views(items: list[StorageTierQuota]) -> list[StorageTierQuotaView]:
    views: list[StorageTierQuotaView] = []
    for item in items:
        views.append(to_storage_tier_quota_view(item))
    return views


def sum_storage_tier_quota_view(view: StorageTierQuotaView) -> float:
    parsed_cost = float(view.cost)
    parsed_ceiling = float(view.ceiling)
    parsed_drift = float(view.drift_text)
    return parsed_cost + parsed_ceiling + parsed_drift


@dataclass
class StorageTierQuotaReport:
    """Totals of storage tier quotas by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_storage_tier_quota_report(
    title: str,
    items: list[StorageTierQuota],
    clock: Clock,
) -> StorageTierQuotaReport:
    groups: dict[str, list[StorageTierQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return StorageTierQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StorageTierQuotaService:
    """Moves storage tier quotas through their life cycle and keeps a journal of what it did."""

    store: StorageTierQuotaStore
    validator: StorageTierQuotaValidator
    clock: Clock
    journal: list[str]
    engine: StorageTierQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier quota {code} not found")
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


def new_storage_tier_quota_service(
    store: StorageTierQuotaStore,
    clock: Clock,
    flags: Registry,
) -> StorageTierQuotaService:
    return StorageTierQuotaService(
        store=store,
        validator=default_storage_tier_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_storage_tier_quota_engine(flags),
    )


def merge_storage_tier_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def storage_tier_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def storage_tier_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_storage_tier_quota_code(code: str) -> str:
    """Puts a storage tier quota code in its canonical STQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STQ-"):
        return clean
    return f"STQ-{clean.replace(' ', '-')}"
