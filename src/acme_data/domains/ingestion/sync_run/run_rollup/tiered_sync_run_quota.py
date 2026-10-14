"""Tiered sync run quotas: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredSyncRunQuotaStatus(StrEnum):
    """Where a tiered sync run quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredSyncRunQuota:
    """A tiered sync run quota as the sync run team keeps it."""

    code: str
    name: str
    schema_version: int
    phone: str
    weight: float
    active: bool
    status: TieredSyncRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSyncRunQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredSyncRunQuotaStatus) -> bool:
        match self.status:
            case TieredSyncRunQuotaStatus.PLANNED:
                return next_ == TieredSyncRunQuotaStatus.COMPLETED
            case TieredSyncRunQuotaStatus.SCHEDULED:
                return next_ == TieredSyncRunQuotaStatus.COMPLETED
            case TieredSyncRunQuotaStatus.IN_PROGRESS:
                return next_ == TieredSyncRunQuotaStatus.COMPLETED or next_ == TieredSyncRunQuotaStatus.CANCELLED
            case TieredSyncRunQuotaStatus.COMPLETED:
                match next_:
                    case TieredSyncRunQuotaStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredSyncRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered sync run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(self.weight - float(self.schema_version), 2)

    def copy(self) -> TieredSyncRunQuota:
        return TieredSyncRunQuota(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            phone=self.phone,
            weight=self.weight,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_sync_run_quota(code: str, name: str) -> TieredSyncRunQuota:
    """Starts a tiered sync run quota in status planned."""
    return TieredSyncRunQuota(
        code=code,
        name=name,
        schema_version=0,
        phone="",
        weight=0.0,
        active=False,
        status=TieredSyncRunQuotaStatus.PLANNED,
    )


class TieredSyncRunQuotaRule(Protocol):
    """A rule a tiered sync run quota must pass. Check returns its problems, or none."""

    def check(self, item: TieredSyncRunQuota) -> list[str]: ...


@dataclass
class TieredSyncRunQuotaAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: TieredSyncRunQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is blocked"]
        return []


@dataclass
class TieredSyncRunQuotaWeightRangeRule:
    min: float
    max: float

    def check(self, item: TieredSyncRunQuota) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSyncRunQuotaRequiredCodeRule:
    message: str

    def check(self, item: TieredSyncRunQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSyncRunQuotaCodeLengthRule:
    max_length: int

    def check(self, item: TieredSyncRunQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSyncRunQuotaValidator:
    """Runs every rule of a tiered sync run quota."""

    rules: list[TieredSyncRunQuotaRule]

    def validate(self, item: TieredSyncRunQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredSyncRunQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSyncRunQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_sync_run_quota_validator() -> TieredSyncRunQuotaValidator:
    return TieredSyncRunQuotaValidator(
        rules=[TieredSyncRunQuotaAllowedPhoneRule(allowed=["tiered"]), TieredSyncRunQuotaWeightRangeRule(min=9.4, max=3818.5), TieredSyncRunQuotaRequiredCodeRule(message="tiered sync run quota needs an entry"), TieredSyncRunQuotaCodeLengthRule(max_length=80)],
    )


class TieredSyncRunQuotaStore(Protocol):
    """Keeps tiered sync run quotas by code."""

    def find(self, code: str) -> TieredSyncRunQuota | None: ...

    def save(self, item: TieredSyncRunQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSyncRunQuota]: ...


@dataclass
class MemoryTieredSyncRunQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSyncRunQuota]
    order: list[str]

    def find(self, code: str) -> TieredSyncRunQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSyncRunQuota) -> None:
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

    def list(self) -> list[TieredSyncRunQuota]:
        out: list[TieredSyncRunQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_sync_run_quota_store() -> TieredSyncRunQuotaStore:
    return MemoryTieredSyncRunQuotaStore(items={}, order=[])


@dataclass
class CachedTieredSyncRunQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSyncRunQuotaStore
    entries: dict[str, TieredSyncRunQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSyncRunQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSyncRunQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSyncRunQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSyncRunQuota]:
        return self.inner.list()


def new_cached_tiered_sync_run_quota_store(
    inner: MemoryTieredSyncRunQuotaStore,
    ttl: int,
    clock: Clock,
) -> TieredSyncRunQuotaStore:
    return CachedTieredSyncRunQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredSyncRunQuotaQuery:
    """Selects tiered sync run quotas. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSyncRunQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSyncRunQuota]) -> list[TieredSyncRunQuota]:
        matched: list[TieredSyncRunQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_sync_run_quotas(
    store: TieredSyncRunQuotaStore,
    query: TieredSyncRunQuotaQuery,
) -> list[TieredSyncRunQuota]:
    return query.apply(store.list())


class TieredSyncRunQuotaAdjuster(Protocol):
    """One step of the tiered sync run quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredSyncRunQuota, value: float) -> float: ...


@dataclass
class RoundingTieredSyncRunQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredSyncRunQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredSyncRunQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredSyncRunQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredSyncRunQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredSyncRunQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSyncRunQuotaEngine:
    """Runs the tiered sync run quota steps in order and keeps a trace of each."""

    steps: list[TieredSyncRunQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredSyncRunQuota) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[TieredSyncRunQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_sync_run_quota_engine() -> TieredSyncRunQuotaEngine:
    return TieredSyncRunQuotaEngine(
        steps=[RoundingTieredSyncRunQuotaAdjuster(step=0.5), PercentTieredSyncRunQuotaAdjuster(percent=6.4), CapTieredSyncRunQuotaAdjuster(cap=8561.0)],
        trace=[],
        floor=3.0,
        ceiling=44703.4,
    )


@dataclass
class TieredSyncRunQuotaView:
    """How screens and exports show a tiered sync run quota."""

    code_text: str
    name: str
    schema_version: str
    phone: str
    weight: str
    active_text: str
    status_label: str


def to_tiered_sync_run_quota_view(item: TieredSyncRunQuota) -> TieredSyncRunQuotaView:
    return TieredSyncRunQuotaView(
        code_text=item.code,
        name=truncate(item.name, 120),
        schema_version=str(item.schema_version),
        phone=truncate(item.phone, 64),
        weight=format(item.weight, ".2f"),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_tiered_sync_run_quota_views(items: list[TieredSyncRunQuota]) -> list[TieredSyncRunQuotaView]:
    views: list[TieredSyncRunQuotaView] = []
    for item in items:
        views.append(to_tiered_sync_run_quota_view(item))
    return views


def sum_tiered_sync_run_quota_view(view: TieredSyncRunQuotaView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_weight = float(view.weight)
    return float(parsed_schema_version) + parsed_weight


@dataclass
class TieredSyncRunQuotaReport:
    """Totals of tiered sync run quotas by name."""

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


def build_tiered_sync_run_quota_report(
    title: str,
    items: list[TieredSyncRunQuota],
    clock: Clock,
) -> TieredSyncRunQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return TieredSyncRunQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_sync_run_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95867.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95867.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_sync_run_quota_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_tiered_sync_run_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-sync-run-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
