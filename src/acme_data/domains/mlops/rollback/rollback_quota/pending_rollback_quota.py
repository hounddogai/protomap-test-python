"""Pending rollback quotas: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingRollbackQuotaStatus(StrEnum):
    """Where a pending rollback quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingRollbackQuota:
    """One pending rollback quota, with what the planners need to act on it."""

    code: str
    name: str
    visible: bool
    limit: int
    feature_name: str
    owner_id: str
    bytes_scanned: int
    margin: float
    status: PendingRollbackQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingRollbackQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingRollbackQuotaStatus) -> bool:
        match self.status:
            case PendingRollbackQuotaStatus.REQUESTED:
                match next_:
                    case PendingRollbackQuotaStatus.EXPIRED:
                        return True
                return False
            case PendingRollbackQuotaStatus.GRANTED:
                match next_:
                    case PendingRollbackQuotaStatus.REVOKED | PendingRollbackQuotaStatus.EXPIRED:
                        return True
                return False
            case PendingRollbackQuotaStatus.REVOKED:
                match next_:
                    case PendingRollbackQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingRollbackQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending rollback quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(self.margin * float(self.bytes_scanned), 2)

    def copy(self) -> PendingRollbackQuota:
        return PendingRollbackQuota(
            code=self.code,
            name=self.name,
            visible=self.visible,
            limit=self.limit,
            feature_name=self.feature_name,
            owner_id=self.owner_id,
            bytes_scanned=self.bytes_scanned,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_rollback_quota(code: str, name: str) -> PendingRollbackQuota:
    """Starts a pending rollback quota in status requested."""
    return PendingRollbackQuota(
        code=code,
        name=name,
        visible=False,
        limit=0,
        feature_name="",
        owner_id="",
        bytes_scanned=0,
        margin=0.0,
        status=PendingRollbackQuotaStatus.REQUESTED,
    )


class PendingRollbackQuotaRule(Protocol):
    """A rule a pending rollback quota must pass. Check returns its problems, or none."""

    def check(self, item: PendingRollbackQuota) -> list[str]: ...


@dataclass
class PendingRollbackQuotaBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PendingRollbackQuota) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class PendingRollbackQuotaVisibleGuardRule:
    limit: int

    def check(self, item: PendingRollbackQuota) -> list[str]:
        if item.visible and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while visible"]
        return []


@dataclass
class PendingRollbackQuotaLimitRangeRule:
    min: int
    max: int

    def check(self, item: PendingRollbackQuota) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PendingRollbackQuotaValidator:
    """Runs every rule of a pending rollback quota."""

    rules: list[PendingRollbackQuotaRule]

    def validate(self, item: PendingRollbackQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingRollbackQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingRollbackQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_rollback_quota_validator() -> PendingRollbackQuotaValidator:
    return PendingRollbackQuotaValidator(
        rules=[PendingRollbackQuotaBytesScannedRangeRule(min=64, max=255), PendingRollbackQuotaVisibleGuardRule(limit=255), PendingRollbackQuotaLimitRangeRule(min=16, max=64)],
    )


class PendingRollbackQuotaStore(Protocol):
    """Keeps pending rollback quotas by code."""

    def find(self, code: str) -> PendingRollbackQuota | None: ...

    def save(self, item: PendingRollbackQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingRollbackQuota]: ...


@dataclass
class MemoryPendingRollbackQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingRollbackQuota]
    order: list[str]

    def find(self, code: str) -> PendingRollbackQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingRollbackQuota) -> None:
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

    def list(self) -> list[PendingRollbackQuota]:
        out: list[PendingRollbackQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_rollback_quota_store() -> PendingRollbackQuotaStore:
    return MemoryPendingRollbackQuotaStore(items={}, order=[])


@dataclass
class CachedPendingRollbackQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingRollbackQuotaStore
    entries: dict[str, PendingRollbackQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingRollbackQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingRollbackQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingRollbackQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingRollbackQuota]:
        return self.inner.list()


def new_cached_pending_rollback_quota_store(
    inner: MemoryPendingRollbackQuotaStore,
    ttl: int,
    clock: Clock,
) -> PendingRollbackQuotaStore:
    return CachedPendingRollbackQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingRollbackQuotaQuery:
    """Selects pending rollback quotas. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingRollbackQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingRollbackQuota]) -> list[PendingRollbackQuota]:
        matched: list[PendingRollbackQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_rollback_quotas(
    store: PendingRollbackQuotaStore,
    query: PendingRollbackQuotaQuery,
) -> list[PendingRollbackQuota]:
    return query.apply(store.list())


class PendingRollbackQuotaFactor(Protocol):
    """One step of the pending rollback quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingRollbackQuota, value: float) -> float: ...


@dataclass
class TieredPendingRollbackQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingRollbackQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NamePendingRollbackQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingRollbackQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingRollbackQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingRollbackQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingRollbackQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingRollbackQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPendingRollbackQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingRollbackQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingRollbackQuotaEngine:
    """Runs the pending rollback quota steps in order and keeps a trace of each."""

    steps: list[PendingRollbackQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingRollbackQuota) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingRollbackQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_rollback_quota_engine(flags: Registry) -> PendingRollbackQuotaEngine:
    return PendingRollbackQuotaEngine(
        steps=[TieredPendingRollbackQuotaAdjuster(bounds=[7289.0, 7916.0], rates=[0.96, 1.19]), NamePendingRollbackQuotaAdjuster(factors={"retail": 1.03}), FlaggedPendingRollbackQuotaAdjuster(flags=flags, flag="pending-rollback-quota-primary", percent=7.4), CapPendingRollbackQuotaAdjuster(cap=46042.0), RoundingPendingRollbackQuotaAdjuster(step=0.1)],
        trace=[],
        floor=1.8,
        ceiling=82284.2,
    )


@dataclass
class PendingRollbackQuotaView:
    """How screens and exports show a pending rollback quota."""

    code: str
    name: str
    visible: str
    limit: str
    feature_name: str
    owner_id: str
    bytes_scanned: str
    margin: str
    status_label: str


def to_pending_rollback_quota_view(item: PendingRollbackQuota) -> PendingRollbackQuotaView:
    return PendingRollbackQuotaView(
        code=item.code,
        name=truncate(item.name, 80),
        visible=f"{item.visible}",
        limit=str(item.limit),
        feature_name=item.feature_name,
        owner_id=truncate(item.owner_id, 64),
        bytes_scanned=str(item.bytes_scanned),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_rollback_quota_views(items: list[PendingRollbackQuota]) -> list[PendingRollbackQuotaView]:
    views: list[PendingRollbackQuotaView] = []
    for item in items:
        views.append(to_pending_rollback_quota_view(item))
    return views


def sum_pending_rollback_quota_view(view: PendingRollbackQuotaView) -> float:
    parsed_limit = int(view.limit)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_margin = float(view.margin)
    return float(parsed_limit) + float(parsed_bytes_scanned) + parsed_margin


@dataclass
class PendingRollbackQuotaReport:
    """Totals of pending rollback quotas by name."""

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


def build_pending_rollback_quota_report(
    title: str,
    items: list[PendingRollbackQuota],
    clock: Clock,
) -> PendingRollbackQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return PendingRollbackQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingRollbackQuotaCoordinator:
    """Moves pending rollback quotas through their life cycle and keeps a journal of what it did."""

    store: PendingRollbackQuotaStore
    validator: PendingRollbackQuotaValidator
    clock: Clock
    journal: list[str]
    engine: PendingRollbackQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending rollback quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingRollbackQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending rollback quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingRollbackQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending rollback quota {code} not found")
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


def new_pending_rollback_quota_coordinator(
    store: PendingRollbackQuotaStore,
    clock: Clock,
    flags: Registry,
) -> PendingRollbackQuotaCoordinator:
    return PendingRollbackQuotaCoordinator(
        store=store,
        validator=default_pending_rollback_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_rollback_quota_engine(flags),
    )


def normalize_pending_rollback_quota_code(code: str) -> str:
    """Puts a pending rollback quota code in its canonical PRQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRQ-"):
        return clean
    return f"PRQ-{clean.replace(' ', '-')}"


def pending_rollback_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
