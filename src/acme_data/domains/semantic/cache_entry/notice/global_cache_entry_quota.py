"""Global cache entry quotas: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalCacheEntryQuotaStatus(StrEnum):
    """Where a global cache entry quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalCacheEntryQuota:
    """One global cache entry quota, with what the planners need to act on it."""

    code: str
    name: str
    ceiling: float
    budget: float
    row_count: int
    pinned: bool
    country: str
    status: GlobalCacheEntryQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCacheEntryQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalCacheEntryQuotaStatus) -> bool:
        match self.status:
            case GlobalCacheEntryQuotaStatus.IDLE:
                match next_:
                    case GlobalCacheEntryQuotaStatus.DRAINING:
                        return True
                return False
            case GlobalCacheEntryQuotaStatus.WARMING:
                match next_:
                    case GlobalCacheEntryQuotaStatus.STOPPED:
                        return True
                return False
            case GlobalCacheEntryQuotaStatus.READY:
                match next_:
                    case GlobalCacheEntryQuotaStatus.DRAINING | GlobalCacheEntryQuotaStatus.STOPPED:
                        return True
                return False
            case GlobalCacheEntryQuotaStatus.DRAINING:
                return next_ == GlobalCacheEntryQuotaStatus.STOPPED
        return False

    def move_to(self, next_: GlobalCacheEntryQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cache entry quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global cache entry quota'} {self.code}"

    def effective_load(self) -> float:
        return round(self.ceiling * float(self.row_count), 2)

    def copy(self) -> GlobalCacheEntryQuota:
        return GlobalCacheEntryQuota(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            budget=self.budget,
            row_count=self.row_count,
            pinned=self.pinned,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_cache_entry_quota(code: str, name: str) -> GlobalCacheEntryQuota:
    """Starts a global cache entry quota in status idle."""
    return GlobalCacheEntryQuota(
        code=code,
        name=name,
        ceiling=0.0,
        budget=0.0,
        row_count=0,
        pinned=False,
        country="",
        status=GlobalCacheEntryQuotaStatus.IDLE,
    )


class GlobalCacheEntryQuotaRule(Protocol):
    """A rule a global cache entry quota must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCacheEntryQuota) -> list[str]: ...


@dataclass
class GlobalCacheEntryQuotaRequiredCountryRule:
    message: str

    def check(self, item: GlobalCacheEntryQuota) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCacheEntryQuotaPinnedGuardRule:
    limit: float

    def check(self, item: GlobalCacheEntryQuota) -> list[str]:
        if item.pinned and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while pinned"]
        return []


@dataclass
class GlobalCacheEntryQuotaCodeLengthRule:
    max_length: int

    def check(self, item: GlobalCacheEntryQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCacheEntryQuotaRequiredCodeRule:
    message: str

    def check(self, item: GlobalCacheEntryQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCacheEntryQuotaRowCountRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCacheEntryQuota) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class GlobalCacheEntryQuotaValidator:
    """Runs every rule of a global cache entry quota."""

    rules: list[GlobalCacheEntryQuotaRule]

    def validate(self, item: GlobalCacheEntryQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalCacheEntryQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCacheEntryQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cache_entry_quota_validator() -> GlobalCacheEntryQuotaValidator:
    return GlobalCacheEntryQuotaValidator(
        rules=[GlobalCacheEntryQuotaRequiredCountryRule(message="global cache entry quota needs an entry"), GlobalCacheEntryQuotaPinnedGuardRule(limit=0.8), GlobalCacheEntryQuotaCodeLengthRule(max_length=64), GlobalCacheEntryQuotaRequiredCodeRule(message="global cache entry quota needs an entry"), GlobalCacheEntryQuotaRowCountRangeRule(min=64, max=86400)],
    )


class GlobalCacheEntryQuotaStore(Protocol):
    """Keeps global cache entry quotas by code."""

    def find(self, code: str) -> GlobalCacheEntryQuota | None: ...

    def save(self, item: GlobalCacheEntryQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCacheEntryQuota]: ...


@dataclass
class MemoryGlobalCacheEntryQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCacheEntryQuota]
    order: list[str]

    def find(self, code: str) -> GlobalCacheEntryQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCacheEntryQuota) -> None:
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

    def list(self) -> list[GlobalCacheEntryQuota]:
        out: list[GlobalCacheEntryQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_cache_entry_quota_store() -> GlobalCacheEntryQuotaStore:
    return MemoryGlobalCacheEntryQuotaStore(items={}, order=[])


@dataclass
class CachedGlobalCacheEntryQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCacheEntryQuotaStore
    entries: dict[str, GlobalCacheEntryQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCacheEntryQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCacheEntryQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCacheEntryQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCacheEntryQuota]:
        return self.inner.list()


def new_cached_global_cache_entry_quota_store(
    inner: MemoryGlobalCacheEntryQuotaStore,
    ttl: int,
    clock: Clock,
) -> GlobalCacheEntryQuotaStore:
    return CachedGlobalCacheEntryQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCacheEntryQuotaQuery:
    """Selects global cache entry quotas. Empty fields match all."""

    country: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCacheEntryQuota) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCacheEntryQuota]) -> list[GlobalCacheEntryQuota]:
        matched: list[GlobalCacheEntryQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_cache_entry_quotas(
    store: GlobalCacheEntryQuotaStore,
    query: GlobalCacheEntryQuotaQuery,
) -> list[GlobalCacheEntryQuota]:
    return query.apply(store.list())


class GlobalCacheEntryQuotaStep(Protocol):
    """One step of the global cache entry quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCacheEntryQuota, value: float) -> float: ...


@dataclass
class PercentGlobalCacheEntryQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalCacheEntryQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalCacheEntryQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCacheEntryQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalCacheEntryQuotaBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: GlobalCacheEntryQuota, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class CapGlobalCacheEntryQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalCacheEntryQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalCacheEntryQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalCacheEntryQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalCacheEntryQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalCacheEntryQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalCacheEntryQuotaEngine:
    """Runs the global cache entry quota steps in order and keeps a trace of each."""

    steps: list[GlobalCacheEntryQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalCacheEntryQuota) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalCacheEntryQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_cache_entry_quota_engine() -> GlobalCacheEntryQuotaEngine:
    return GlobalCacheEntryQuotaEngine(
        steps=[PercentGlobalCacheEntryQuotaAdjuster(percent=-19.4), RoundingGlobalCacheEntryQuotaAdjuster(step=1.0), GlobalCacheEntryQuotaBudgetOffsetAdjuster(weight=0.27), CapGlobalCacheEntryQuotaAdjuster(cap=42289.0), TieredGlobalCacheEntryQuotaAdjuster(bounds=[4303.0, 4309.0, 4510.0, 6020.0], rates=[1.12, 1.02, 1.15, 0.92]), MinimumGlobalCacheEntryQuotaAdjuster(minimum=27.7)],
        trace=[],
        floor=2.7,
        ceiling=36018.6,
    )


@dataclass
class GlobalCacheEntryQuotaView:
    """How screens and exports show a global cache entry quota."""

    code: str
    name: str
    ceiling_text: str
    budget_text: str
    row_count: str
    pinned_text: str
    country: str
    status_label: str


def to_global_cache_entry_quota_view(item: GlobalCacheEntryQuota) -> GlobalCacheEntryQuotaView:
    return GlobalCacheEntryQuotaView(
        code=item.code,
        name=item.name,
        ceiling_text=format(item.ceiling, ".2f"),
        budget_text=format(item.budget, ".2f"),
        row_count=str(item.row_count),
        pinned_text=f"{item.pinned}",
        country=truncate(item.country, 64),
        status_label=f"{item.status}".upper(),
    )


def to_global_cache_entry_quota_views(items: list[GlobalCacheEntryQuota]) -> list[GlobalCacheEntryQuotaView]:
    views: list[GlobalCacheEntryQuotaView] = []
    for item in items:
        views.append(to_global_cache_entry_quota_view(item))
    return views


def sum_global_cache_entry_quota_view(view: GlobalCacheEntryQuotaView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_budget = float(view.budget_text)
    parsed_row_count = int(view.row_count)
    return parsed_ceiling + parsed_budget + float(parsed_row_count)


@dataclass
class GlobalCacheEntryQuotaReport:
    """Totals of global cache entry quotas by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_global_cache_entry_quota_report(
    title: str,
    items: list[GlobalCacheEntryQuota],
    clock: Clock,
) -> GlobalCacheEntryQuotaReport:
    groups: dict[str, list[GlobalCacheEntryQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalCacheEntryQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return GlobalCacheEntryQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalCacheEntryQuotaManager:
    """Moves global cache entry quotas through their life cycle and keeps a journal of what it did."""

    store: GlobalCacheEntryQuotaStore
    validator: GlobalCacheEntryQuotaValidator
    clock: Clock
    journal: list[str]
    engine: GlobalCacheEntryQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cache entry quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalCacheEntryQuotaStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cache entry quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalCacheEntryQuotaStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cache entry quota {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_global_cache_entry_quota_manager(
    store: GlobalCacheEntryQuotaStore,
    clock: Clock,
) -> GlobalCacheEntryQuotaManager:
    return GlobalCacheEntryQuotaManager(
        store=store,
        validator=default_global_cache_entry_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_global_cache_entry_quota_engine(),
    )


def classify_global_cache_entry_quota(score: float) -> str:
    """Names the band a global cache entry quota score falls in."""
    if score < 37.7:
        return "medium"
    if score < 90.8:
        return "high"
    return "ok"


def global_cache_entry_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
