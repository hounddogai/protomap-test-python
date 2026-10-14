"""Legacy storage tier quotas: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyStorageTierQuotaStatus(StrEnum):
    """Where a legacy storage tier quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyStorageTierQuota:
    """One legacy storage tier quota, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    bytes_scanned: int
    source: str
    retries: int
    status: LegacyStorageTierQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyStorageTierQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyStorageTierQuotaStatus) -> bool:
        match self.status:
            case LegacyStorageTierQuotaStatus.CREATED:
                return next_ == LegacyStorageTierQuotaStatus.VALIDATED
            case LegacyStorageTierQuotaStatus.VALIDATED:
                match next_:
                    case LegacyStorageTierQuotaStatus.PUBLISHED:
                        return True
                return False
            case LegacyStorageTierQuotaStatus.PUBLISHED:
                return next_ == LegacyStorageTierQuotaStatus.RETIRED
        return False

    def move_to(self, next_: LegacyStorageTierQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy storage tier quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(self.discount + float(self.retries), 2)

    def copy(self) -> LegacyStorageTierQuota:
        return LegacyStorageTierQuota(
            code=self.code,
            name=self.name,
            discount=self.discount,
            bytes_scanned=self.bytes_scanned,
            source=self.source,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_storage_tier_quota(code: str, name: str) -> LegacyStorageTierQuota:
    """Starts a legacy storage tier quota in status created."""
    return LegacyStorageTierQuota(
        code=code,
        name=name,
        discount=0.0,
        bytes_scanned=0,
        source="",
        retries=0,
        status=LegacyStorageTierQuotaStatus.CREATED,
    )


class LegacyStorageTierQuotaRule(Protocol):
    """A rule a legacy storage tier quota must pass. Check returns its problems, or none."""

    def check(self, item: LegacyStorageTierQuota) -> list[str]: ...


@dataclass
class LegacyStorageTierQuotaDiscountRangeRule:
    min: float
    max: float

    def check(self, item: LegacyStorageTierQuota) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyStorageTierQuotaRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyStorageTierQuota) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyStorageTierQuotaNameLengthRule:
    max_length: int

    def check(self, item: LegacyStorageTierQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyStorageTierQuotaBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: LegacyStorageTierQuota) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class LegacyStorageTierQuotaCodePrefixRule:
    prefix: str

    def check(self, item: LegacyStorageTierQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyStorageTierQuotaValidator:
    """Runs every rule of a legacy storage tier quota."""

    rules: list[LegacyStorageTierQuotaRule]

    def validate(self, item: LegacyStorageTierQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyStorageTierQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyStorageTierQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_storage_tier_quota_validator() -> LegacyStorageTierQuotaValidator:
    return LegacyStorageTierQuotaValidator(
        rules=[LegacyStorageTierQuotaDiscountRangeRule(min=3.1, max=1166.1), LegacyStorageTierQuotaRetriesRangeRule(min=16, max=1000), LegacyStorageTierQuotaNameLengthRule(max_length=64), LegacyStorageTierQuotaBytesScannedRangeRule(min=16, max=120), LegacyStorageTierQuotaCodePrefixRule(prefix="Q")],
    )


class LegacyStorageTierQuotaStore(Protocol):
    """Keeps legacy storage tier quotas by code."""

    def find(self, code: str) -> LegacyStorageTierQuota | None: ...

    def save(self, item: LegacyStorageTierQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyStorageTierQuota]: ...


@dataclass
class MemoryLegacyStorageTierQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyStorageTierQuota]
    order: list[str]

    def find(self, code: str) -> LegacyStorageTierQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyStorageTierQuota) -> None:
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

    def list(self) -> list[LegacyStorageTierQuota]:
        out: list[LegacyStorageTierQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_storage_tier_quota_store() -> LegacyStorageTierQuotaStore:
    return MemoryLegacyStorageTierQuotaStore(items={}, order=[])


@dataclass
class CachedLegacyStorageTierQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyStorageTierQuotaStore
    entries: dict[str, LegacyStorageTierQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyStorageTierQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyStorageTierQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyStorageTierQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyStorageTierQuota]:
        return self.inner.list()


def new_cached_legacy_storage_tier_quota_store(
    inner: MemoryLegacyStorageTierQuotaStore,
    ttl: int,
    clock: Clock,
) -> LegacyStorageTierQuotaStore:
    return CachedLegacyStorageTierQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyStorageTierQuotaQuery:
    """Selects legacy storage tier quotas. Empty fields match all."""

    source: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyStorageTierQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyStorageTierQuota]) -> list[LegacyStorageTierQuota]:
        matched: list[LegacyStorageTierQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_storage_tier_quotas(
    store: LegacyStorageTierQuotaStore,
    query: LegacyStorageTierQuotaQuery,
) -> list[LegacyStorageTierQuota]:
    return query.apply(store.list())


class LegacyStorageTierQuotaFactor(Protocol):
    """One step of the legacy storage tier quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyStorageTierQuota, value: float) -> float: ...


@dataclass
class LegacyStorageTierQuotaRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: LegacyStorageTierQuota, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedLegacyStorageTierQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyStorageTierQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyStorageTierQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyStorageTierQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceLegacyStorageTierQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: LegacyStorageTierQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyStorageTierQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyStorageTierQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLegacyStorageTierQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyStorageTierQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyStorageTierQuotaEngine:
    """Runs the legacy storage tier quota steps in order and keeps a trace of each."""

    steps: list[LegacyStorageTierQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyStorageTierQuota) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyStorageTierQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_storage_tier_quota_engine(flags: Registry) -> LegacyStorageTierQuotaEngine:
    return LegacyStorageTierQuotaEngine(
        steps=[LegacyStorageTierQuotaRetriesOffsetAdjuster(weight=0.4), FlaggedLegacyStorageTierQuotaAdjuster(flags=flags, flag="legacy-storage-tier-quota-weighted", percent=-5.4), CapLegacyStorageTierQuotaAdjuster(cap=34196.0), SourceLegacyStorageTierQuotaAdjuster(factors={"west": 0.74, "south": 1.38, "north": 0.74}), RoundingLegacyStorageTierQuotaAdjuster(step=0.5), MinimumLegacyStorageTierQuotaAdjuster(minimum=8.8)],
        trace=[],
        floor=2.3,
        ceiling=54907.8,
    )


@dataclass
class LegacyStorageTierQuotaView:
    """How screens and exports show a legacy storage tier quota."""

    code: str
    name: str
    discount: str
    bytes_scanned: str
    source_text: str
    retries: str
    status_label: str


def to_legacy_storage_tier_quota_view(item: LegacyStorageTierQuota) -> LegacyStorageTierQuotaView:
    return LegacyStorageTierQuotaView(
        code=item.code,
        name=item.name,
        discount=format(item.discount, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        source_text=truncate(item.source, 64),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_storage_tier_quota_views(items: list[LegacyStorageTierQuota]) -> list[LegacyStorageTierQuotaView]:
    views: list[LegacyStorageTierQuotaView] = []
    for item in items:
        views.append(to_legacy_storage_tier_quota_view(item))
    return views


def sum_legacy_storage_tier_quota_view(view: LegacyStorageTierQuotaView) -> float:
    parsed_discount = float(view.discount)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_retries = int(view.retries)
    return parsed_discount + float(parsed_bytes_scanned) + float(parsed_retries)


@dataclass
class LegacyStorageTierQuotaReport:
    """Totals of legacy storage tier quotas by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_legacy_storage_tier_quota_report(
    title: str,
    items: list[LegacyStorageTierQuota],
    clock: Clock,
) -> LegacyStorageTierQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyStorageTierQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_legacy_storage_tier_quota_code(code: str) -> str:
    """Puts a legacy storage tier quota code in its canonical LSTQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSTQ-"):
        return clean
    return f"LSTQ-{clean.replace(' ', '-')}"


def probe_legacy_storage_tier_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-storage-tier-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_storage_tier_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_storage_tier_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92451.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92451.0:
            break
        spent += amount
        accepted += 1
    return accepted
