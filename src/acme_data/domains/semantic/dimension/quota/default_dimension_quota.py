"""Default dimension quotas: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_quota.manual_cache_entry_schedule import ManualCacheEntrySchedule
from acme_data.domains.semantic.cache_entry.entry_quota.strict_cache_entry_checkpoint import (
    strict_cache_entry_checkpoint_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultDimensionQuotaStatus(StrEnum):
    """Where a default dimension quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultDimensionQuota:
    """A default dimension quota as the dimension team keeps it."""

    code: str
    title: str
    checksum: str
    notes: str
    column: str
    capacity: int
    active: bool
    batch_size: int
    dataset_id: str
    timezone: str
    status: DefaultDimensionQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDimensionQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultDimensionQuotaStatus) -> bool:
        match self.status:
            case DefaultDimensionQuotaStatus.REQUESTED:
                return next_ == DefaultDimensionQuotaStatus.GRANTED or next_ == DefaultDimensionQuotaStatus.EXPIRED
            case DefaultDimensionQuotaStatus.GRANTED:
                match next_:
                    case DefaultDimensionQuotaStatus.EXPIRED:
                        return True
                return False
            case DefaultDimensionQuotaStatus.REVOKED:
                return next_ == DefaultDimensionQuotaStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultDimensionQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dimension quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default dimension quota'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.capacity) * float(self.batch_size), 2)

    def copy(self) -> DefaultDimensionQuota:
        return DefaultDimensionQuota(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            notes=self.notes,
            column=self.column,
            capacity=self.capacity,
            active=self.active,
            batch_size=self.batch_size,
            dataset_id=self.dataset_id,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_dimension_quota(code: str, title: str) -> DefaultDimensionQuota:
    """Starts a default dimension quota in status requested."""
    return DefaultDimensionQuota(
        code=code,
        title=title,
        checksum="",
        notes="",
        column="",
        capacity=0,
        active=False,
        batch_size=0,
        dataset_id="",
        timezone="",
        status=DefaultDimensionQuotaStatus.REQUESTED,
    )


class DefaultDimensionQuotaRule(Protocol):
    """A rule a default dimension quota must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDimensionQuota) -> list[str]: ...


@dataclass
class DefaultDimensionQuotaActiveGuardRule:
    limit: int

    def check(self, item: DefaultDimensionQuota) -> list[str]:
        if item.active and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while active"]
        return []


@dataclass
class DefaultDimensionQuotaCodePrefixRule:
    prefix: str

    def check(self, item: DefaultDimensionQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultDimensionQuotaAllowedColumnRule:
    allowed: list[str]

    def check(self, item: DefaultDimensionQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is missing"]
        return []


@dataclass
class DefaultDimensionQuotaValidator:
    """Runs every rule of a default dimension quota."""

    rules: list[DefaultDimensionQuotaRule]

    def validate(self, item: DefaultDimensionQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDimensionQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDimensionQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dimension_quota_validator() -> DefaultDimensionQuotaValidator:
    return DefaultDimensionQuotaValidator(
        rules=[DefaultDimensionQuotaActiveGuardRule(limit=1000), DefaultDimensionQuotaCodePrefixRule(prefix="REF"), DefaultDimensionQuotaAllowedColumnRule(allowed=[])],
    )


class DefaultDimensionQuotaStore(Protocol):
    """Keeps default dimension quotas by code."""

    def find(self, code: str) -> DefaultDimensionQuota | None: ...

    def save(self, item: DefaultDimensionQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDimensionQuota]: ...


@dataclass
class MemoryDefaultDimensionQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDimensionQuota]
    order: list[str]

    def find(self, code: str) -> DefaultDimensionQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDimensionQuota) -> None:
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

    def list(self) -> list[DefaultDimensionQuota]:
        out: list[DefaultDimensionQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_dimension_quota_store() -> DefaultDimensionQuotaStore:
    return MemoryDefaultDimensionQuotaStore(items={}, order=[])


@dataclass
class CachedDefaultDimensionQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDimensionQuotaStore
    entries: dict[str, DefaultDimensionQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDimensionQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDimensionQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDimensionQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDimensionQuota]:
        return self.inner.list()


def new_cached_default_dimension_quota_store(
    inner: MemoryDefaultDimensionQuotaStore,
    ttl: int,
    clock: Clock,
) -> DefaultDimensionQuotaStore:
    return CachedDefaultDimensionQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDimensionQuotaQuery:
    """Selects default dimension quotas. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDimensionQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDimensionQuota]) -> list[DefaultDimensionQuota]:
        matched: list[DefaultDimensionQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_dimension_quotas(
    store: DefaultDimensionQuotaStore,
    query: DefaultDimensionQuotaQuery,
) -> list[DefaultDimensionQuota]:
    return query.apply(store.list())


class DefaultDimensionQuotaFactor(Protocol):
    """One step of the default dimension quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDimensionQuota, value: float) -> float: ...


@dataclass
class RoundingDefaultDimensionQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultDimensionQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultDimensionQuotaCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: DefaultDimensionQuota, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class MinimumDefaultDimensionQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultDimensionQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultDimensionQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultDimensionQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultDimensionQuotaEngine:
    """Runs the default dimension quota steps in order and keeps a trace of each."""

    steps: list[DefaultDimensionQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultDimensionQuota) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[DefaultDimensionQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_dimension_quota_engine() -> DefaultDimensionQuotaEngine:
    return DefaultDimensionQuotaEngine(
        steps=[RoundingDefaultDimensionQuotaAdjuster(step=1.0), DefaultDimensionQuotaCapacityOffsetAdjuster(weight=1.55), MinimumDefaultDimensionQuotaAdjuster(minimum=28.1), CapDefaultDimensionQuotaAdjuster(cap=46474.0)],
        trace=[],
        floor=3.8,
        ceiling=90749.2,
    )


@dataclass
class DefaultDimensionQuotaView:
    """How screens and exports show a default dimension quota."""

    code: str
    title: str
    checksum_text: str
    notes: str
    column_text: str
    capacity: str
    active_text: str
    batch_size_text: str
    dataset_id: str
    timezone: str
    status_label: str


def to_default_dimension_quota_view(item: DefaultDimensionQuota) -> DefaultDimensionQuotaView:
    return DefaultDimensionQuotaView(
        code=item.code,
        title=item.title,
        checksum_text=item.checksum,
        notes=truncate(item.notes, 64),
        column_text=item.column,
        capacity=str(item.capacity),
        active_text=f"{item.active}",
        batch_size_text=str(item.batch_size),
        dataset_id=item.dataset_id,
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_default_dimension_quota_views(items: list[DefaultDimensionQuota]) -> list[DefaultDimensionQuotaView]:
    views: list[DefaultDimensionQuotaView] = []
    for item in items:
        views.append(to_default_dimension_quota_view(item))
    return views


def sum_default_dimension_quota_view(view: DefaultDimensionQuotaView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_capacity) + float(parsed_batch_size)


@dataclass
class DefaultDimensionQuotaReport:
    """Totals of default dimension quotas by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_default_dimension_quota_report(
    title: str,
    items: list[DefaultDimensionQuota],
    clock: Clock,
) -> DefaultDimensionQuotaReport:
    groups: dict[str, list[DefaultDimensionQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultDimensionQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return DefaultDimensionQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultDimensionQuotaCoordinator:
    """Moves default dimension quotas through their life cycle and keeps a journal of what it did."""

    store: DefaultDimensionQuotaStore
    validator: DefaultDimensionQuotaValidator
    clock: Clock
    journal: list[str]
    engine: DefaultDimensionQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dimension quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultDimensionQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dimension quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultDimensionQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dimension quota {code} not found")
        result = self.engine.evaluate(item)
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


def new_default_dimension_quota_coordinator(
    store: DefaultDimensionQuotaStore,
    clock: Clock,
) -> DefaultDimensionQuotaCoordinator:
    return DefaultDimensionQuotaCoordinator(
        store=store,
        validator=default_default_dimension_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_default_dimension_quota_engine(),
    )


def default_dimension_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_default_dimension_quota_code(code: str) -> str:
    """Puts a default dimension quota code in its canonical DDQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DDQ-"):
        return clean
    return f"DDQ-{clean.replace(' ', '-')}"


def summarize_manual_cache_entry_schedules_for_quota(items: list[ManualCacheEntrySchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_default_dimension_quotas_from_schedule(
    items: list[ManualCacheEntrySchedule],
) -> list[DefaultDimensionQuota]:
    out: list[DefaultDimensionQuota] = []
    for item in items:
        derived = new_default_dimension_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_default_dimension_quota(item: DefaultDimensionQuota) -> str:
    return strict_cache_entry_checkpoint_bucket(item.projected_value())
