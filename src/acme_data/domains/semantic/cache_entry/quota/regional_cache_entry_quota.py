"""Regional cache entry quotas: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalCacheEntryQuotaStatus(StrEnum):
    """Where a regional cache entry quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalCacheEntryQuota:
    """A regional cache entry quota as the cache entry team keeps it."""

    code: str
    title: str
    checksum: str
    retries: int
    revision: int
    ratio: float
    updated_at: int
    model_id: str
    status: RegionalCacheEntryQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCacheEntryQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalCacheEntryQuotaStatus) -> bool:
        match self.status:
            case RegionalCacheEntryQuotaStatus.PROPOSED:
                match next_:
                    case RegionalCacheEntryQuotaStatus.APPROVED | RegionalCacheEntryQuotaStatus.REJECTED:
                        return True
                return False
            case RegionalCacheEntryQuotaStatus.APPROVED:
                return next_ == RegionalCacheEntryQuotaStatus.WITHDRAWN
            case RegionalCacheEntryQuotaStatus.REJECTED:
                match next_:
                    case RegionalCacheEntryQuotaStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCacheEntryQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cache entry quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_volume(self) -> float:
        return round(float(self.revision) + self.ratio, 2)

    def copy(self) -> RegionalCacheEntryQuota:
        return RegionalCacheEntryQuota(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            retries=self.retries,
            revision=self.revision,
            ratio=self.ratio,
            updated_at=self.updated_at,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_cache_entry_quota(code: str, title: str) -> RegionalCacheEntryQuota:
    """Starts a regional cache entry quota in status proposed."""
    return RegionalCacheEntryQuota(
        code=code,
        title=title,
        checksum="",
        retries=0,
        revision=0,
        ratio=0.0,
        updated_at=0,
        model_id="",
        status=RegionalCacheEntryQuotaStatus.PROPOSED,
    )


class RegionalCacheEntryQuotaRule(Protocol):
    """A rule a regional cache entry quota must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCacheEntryQuota) -> list[str]: ...


@dataclass
class RegionalCacheEntryQuotaRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCacheEntryQuota) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class RegionalCacheEntryQuotaCodeLengthRule:
    max_length: int

    def check(self, item: RegionalCacheEntryQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCacheEntryQuotaChecksumLengthRule:
    max_length: int

    def check(self, item: RegionalCacheEntryQuota) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCacheEntryQuotaTitleLengthRule:
    max_length: int

    def check(self, item: RegionalCacheEntryQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCacheEntryQuotaCodePrefixRule:
    prefix: str

    def check(self, item: RegionalCacheEntryQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalCacheEntryQuotaModelIdLengthRule:
    max_length: int

    def check(self, item: RegionalCacheEntryQuota) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCacheEntryQuotaValidator:
    """Runs every rule of a regional cache entry quota."""

    rules: list[RegionalCacheEntryQuotaRule]

    def validate(self, item: RegionalCacheEntryQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalCacheEntryQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCacheEntryQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cache_entry_quota_validator() -> RegionalCacheEntryQuotaValidator:
    return RegionalCacheEntryQuotaValidator(
        rules=[RegionalCacheEntryQuotaRetriesRangeRule(min=1000, max=86400), RegionalCacheEntryQuotaCodeLengthRule(max_length=86400), RegionalCacheEntryQuotaChecksumLengthRule(max_length=86400), RegionalCacheEntryQuotaTitleLengthRule(max_length=120), RegionalCacheEntryQuotaCodePrefixRule(prefix="X"), RegionalCacheEntryQuotaModelIdLengthRule(max_length=1000)],
    )


class RegionalCacheEntryQuotaStore(Protocol):
    """Keeps regional cache entry quotas by code."""

    def find(self, code: str) -> RegionalCacheEntryQuota | None: ...

    def save(self, item: RegionalCacheEntryQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCacheEntryQuota]: ...


@dataclass
class MemoryRegionalCacheEntryQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCacheEntryQuota]
    order: list[str]

    def find(self, code: str) -> RegionalCacheEntryQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCacheEntryQuota) -> None:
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

    def list(self) -> list[RegionalCacheEntryQuota]:
        out: list[RegionalCacheEntryQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cache_entry_quota_store() -> RegionalCacheEntryQuotaStore:
    return MemoryRegionalCacheEntryQuotaStore(items={}, order=[])


@dataclass
class CachedRegionalCacheEntryQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCacheEntryQuotaStore
    entries: dict[str, RegionalCacheEntryQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCacheEntryQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCacheEntryQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCacheEntryQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCacheEntryQuota]:
        return self.inner.list()


def new_cached_regional_cache_entry_quota_store(
    inner: MemoryRegionalCacheEntryQuotaStore,
    ttl: int,
    clock: Clock,
) -> RegionalCacheEntryQuotaStore:
    return CachedRegionalCacheEntryQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCacheEntryQuotaQuery:
    """Selects regional cache entry quotas. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCacheEntryQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCacheEntryQuota]) -> list[RegionalCacheEntryQuota]:
        matched: list[RegionalCacheEntryQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cache_entry_quotas(
    store: RegionalCacheEntryQuotaStore,
    query: RegionalCacheEntryQuotaQuery,
) -> list[RegionalCacheEntryQuota]:
    return query.apply(store.list())


class RegionalCacheEntryQuotaFactor(Protocol):
    """One step of the regional cache entry quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCacheEntryQuota, value: float) -> float: ...


@dataclass
class RoundingRegionalCacheEntryQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalCacheEntryQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalCacheEntryQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCacheEntryQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalCacheEntryQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCacheEntryQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalCacheEntryQuotaEngine:
    """Runs the regional cache entry quota steps in order and keeps a trace of each."""

    steps: list[RegionalCacheEntryQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalCacheEntryQuota) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalCacheEntryQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_cache_entry_quota_engine() -> RegionalCacheEntryQuotaEngine:
    return RegionalCacheEntryQuotaEngine(
        steps=[RoundingRegionalCacheEntryQuotaAdjuster(step=0.05), MinimumRegionalCacheEntryQuotaAdjuster(minimum=29.4), TieredRegionalCacheEntryQuotaAdjuster(bounds=[2210.0, 3112.0], rates=[0.98, 1.05])],
        trace=[],
        floor=1.5,
        ceiling=32811.9,
    )


@dataclass
class RegionalCacheEntryQuotaView:
    """How screens and exports show a regional cache entry quota."""

    code: str
    title_text: str
    checksum: str
    retries: str
    revision: str
    ratio_text: str
    updated_at: str
    model_id_text: str
    status_label: str


def to_regional_cache_entry_quota_view(item: RegionalCacheEntryQuota) -> RegionalCacheEntryQuotaView:
    return RegionalCacheEntryQuotaView(
        code=truncate(item.code, 80),
        title_text=truncate(item.title, 40),
        checksum=truncate(item.checksum, 80),
        retries=str(item.retries),
        revision=str(item.revision),
        ratio_text=format(item.ratio, ".2f"),
        updated_at=str(item.updated_at),
        model_id_text=truncate(item.model_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_regional_cache_entry_quota_views(items: list[RegionalCacheEntryQuota]) -> list[RegionalCacheEntryQuotaView]:
    views: list[RegionalCacheEntryQuotaView] = []
    for item in items:
        views.append(to_regional_cache_entry_quota_view(item))
    return views


def sum_regional_cache_entry_quota_view(view: RegionalCacheEntryQuotaView) -> float:
    parsed_retries = int(view.retries)
    parsed_revision = int(view.revision)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_retries) + float(parsed_revision) + parsed_ratio


@dataclass
class RegionalCacheEntryQuotaReport:
    """Totals of regional cache entry quotas by title."""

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


def build_regional_cache_entry_quota_report(
    title: str,
    items: list[RegionalCacheEntryQuota],
    clock: Clock,
) -> RegionalCacheEntryQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalCacheEntryQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalCacheEntryQuotaManager:
    """Moves regional cache entry quotas through their life cycle and keeps a journal of what it did."""

    store: RegionalCacheEntryQuotaStore
    validator: RegionalCacheEntryQuotaValidator
    clock: Clock
    journal: list[str]
    engine: RegionalCacheEntryQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cache entry quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCacheEntryQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cache entry quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCacheEntryQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cache entry quota {code} not found")
        result = self.engine.price(item)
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


def new_regional_cache_entry_quota_manager(
    store: RegionalCacheEntryQuotaStore,
    clock: Clock,
) -> RegionalCacheEntryQuotaManager:
    return RegionalCacheEntryQuotaManager(
        store=store,
        validator=default_regional_cache_entry_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_cache_entry_quota_engine(),
    )


def classify_regional_cache_entry_quota(score: float) -> str:
    """Names the band a regional cache entry quota score falls in."""
    if score < 60.4:
        return "elevated"
    if score < 85.9:
        return "minimal"
    if score < 95.3:
        return "low"
    return "high"


def normalize_regional_cache_entry_quota_code(code: str) -> str:
    """Puts a regional cache entry quota code in its canonical RCEQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCEQ-"):
        return clean
    return f"RCEQ-{clean.replace(' ', '-')}"


def regional_cache_entry_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
