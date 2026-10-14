"""Regional chargeback bundles: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.variance.global_chargeback_quota import (
    GlobalChargebackQuota,
    global_chargeback_quota_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalChargebackBundleStatus(StrEnum):
    """Where a regional chargeback bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalChargebackBundle:
    """The record of a regional chargeback bundle and its current status."""

    code: str
    name: str
    minimum: float
    weight: float
    limit: int
    status: RegionalChargebackBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalChargebackBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalChargebackBundleStatus) -> bool:
        match self.status:
            case RegionalChargebackBundleStatus.DRAFT:
                return next_ == RegionalChargebackBundleStatus.ACTIVE
            case RegionalChargebackBundleStatus.PENDING:
                match next_:
                    case RegionalChargebackBundleStatus.ACTIVE | RegionalChargebackBundleStatus.SUSPENDED:
                        return True
                return False
            case RegionalChargebackBundleStatus.ACTIVE:
                match next_:
                    case RegionalChargebackBundleStatus.SUSPENDED:
                        return True
                return False
            case RegionalChargebackBundleStatus.SUSPENDED:
                match next_:
                    case RegionalChargebackBundleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalChargebackBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional chargeback bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional chargeback bundle'} {self.code}"

    def net_total(self) -> float:
        return round(self.weight + float(self.limit), 2)

    def copy(self) -> RegionalChargebackBundle:
        return RegionalChargebackBundle(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            weight=self.weight,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_chargeback_bundle(code: str, name: str) -> RegionalChargebackBundle:
    """Starts a regional chargeback bundle in status draft."""
    return RegionalChargebackBundle(
        code=code,
        name=name,
        minimum=0.0,
        weight=0.0,
        limit=0,
        status=RegionalChargebackBundleStatus.DRAFT,
    )


class RegionalChargebackBundleRule(Protocol):
    """A rule a regional chargeback bundle must pass. Check returns its problems, or none."""

    def check(self, item: RegionalChargebackBundle) -> list[str]: ...


@dataclass
class RegionalChargebackBundleNameLengthRule:
    max_length: int

    def check(self, item: RegionalChargebackBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalChargebackBundleRequiredNameRule:
    message: str

    def check(self, item: RegionalChargebackBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackBundleLimitRangeRule:
    min: int
    max: int

    def check(self, item: RegionalChargebackBundle) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalChargebackBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalChargebackBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class RegionalChargebackBundleValidator:
    """Runs every rule of a regional chargeback bundle."""

    rules: list[RegionalChargebackBundleRule]

    def validate(self, item: RegionalChargebackBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalChargebackBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalChargebackBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_chargeback_bundle_validator() -> RegionalChargebackBundleValidator:
    return RegionalChargebackBundleValidator(
        rules=[RegionalChargebackBundleNameLengthRule(max_length=1000), RegionalChargebackBundleRequiredNameRule(message="regional chargeback bundle needs a value"), RegionalChargebackBundleLimitRangeRule(min=16, max=1000), RegionalChargebackBundleAllowedCodeRule(allowed=["seasonal", "batched", "global"])],
    )


class RegionalChargebackBundleStore(Protocol):
    """Keeps regional chargeback bundles by code."""

    def find(self, code: str) -> RegionalChargebackBundle | None: ...

    def save(self, item: RegionalChargebackBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalChargebackBundle]: ...


@dataclass
class MemoryRegionalChargebackBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalChargebackBundle]
    order: list[str]

    def find(self, code: str) -> RegionalChargebackBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalChargebackBundle) -> None:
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

    def list(self) -> list[RegionalChargebackBundle]:
        out: list[RegionalChargebackBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_chargeback_bundle_store() -> RegionalChargebackBundleStore:
    return MemoryRegionalChargebackBundleStore(items={}, order=[])


@dataclass
class CachedRegionalChargebackBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalChargebackBundleStore
    entries: dict[str, RegionalChargebackBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalChargebackBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalChargebackBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalChargebackBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalChargebackBundle]:
        return self.inner.list()


def new_cached_regional_chargeback_bundle_store(
    inner: MemoryRegionalChargebackBundleStore,
    ttl: int,
    clock: Clock,
) -> RegionalChargebackBundleStore:
    return CachedRegionalChargebackBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalChargebackBundleQuery:
    """Selects regional chargeback bundles. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalChargebackBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalChargebackBundle]) -> list[RegionalChargebackBundle]:
        matched: list[RegionalChargebackBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_chargeback_bundles(
    store: RegionalChargebackBundleStore,
    query: RegionalChargebackBundleQuery,
) -> list[RegionalChargebackBundle]:
    return query.apply(store.list())


class RegionalChargebackBundleStep(Protocol):
    """One step of the regional chargeback bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalChargebackBundle, value: float) -> float: ...


@dataclass
class TieredRegionalChargebackBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalChargebackBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalChargebackBundleLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: RegionalChargebackBundle, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class PercentRegionalChargebackBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalChargebackBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRegionalChargebackBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalChargebackBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalChargebackBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalChargebackBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRegionalChargebackBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalChargebackBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalChargebackBundleEngine:
    """Runs the regional chargeback bundle steps in order and keeps a trace of each."""

    steps: list[RegionalChargebackBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalChargebackBundle) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalChargebackBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_chargeback_bundle_engine(flags: Registry) -> RegionalChargebackBundleEngine:
    return RegionalChargebackBundleEngine(
        steps=[TieredRegionalChargebackBundleAdjuster(bounds=[4205.0, 5187.0, 8842.0, 8951.0], rates=[1.14, 0.8, 1.17, 1.01]), RegionalChargebackBundleLimitOffsetAdjuster(weight=1.05), PercentRegionalChargebackBundleAdjuster(percent=13.4), FlaggedRegionalChargebackBundleAdjuster(flags=flags, flag="regional-chargeback-bundle-rolling", percent=-9.8), RoundingRegionalChargebackBundleAdjuster(step=0.05), CapRegionalChargebackBundleAdjuster(cap=1096.0)],
        trace=[],
        floor=3.0,
        ceiling=52210.1,
    )


@dataclass
class RegionalChargebackBundleView:
    """How screens and exports show a regional chargeback bundle."""

    code: str
    name_text: str
    minimum_text: str
    weight: str
    limit: str
    status_label: str


def to_regional_chargeback_bundle_view(item: RegionalChargebackBundle) -> RegionalChargebackBundleView:
    return RegionalChargebackBundleView(
        code=truncate(item.code, 40),
        name_text=item.name,
        minimum_text=format(item.minimum, ".2f"),
        weight=format(item.weight, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_regional_chargeback_bundle_views(
    items: list[RegionalChargebackBundle],
) -> list[RegionalChargebackBundleView]:
    views: list[RegionalChargebackBundleView] = []
    for item in items:
        views.append(to_regional_chargeback_bundle_view(item))
    return views


def sum_regional_chargeback_bundle_view(view: RegionalChargebackBundleView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_weight = float(view.weight)
    parsed_limit = int(view.limit)
    return parsed_minimum + parsed_weight + float(parsed_limit)


@dataclass
class RegionalChargebackBundleReport:
    """Totals of regional chargeback bundles by name."""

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


def build_regional_chargeback_bundle_report(
    title: str,
    items: list[RegionalChargebackBundle],
    clock: Clock,
) -> RegionalChargebackBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalChargebackBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_chargeback_bundle_code(code: str) -> str:
    """Puts a regional chargeback bundle code in its canonical RCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCB-"):
        return clean
    return f"RCB-{clean.replace(' ', '-')}"


def regional_chargeback_bundle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_global_chargeback_quotas_for_bundle(items: list[GlobalChargebackQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_regional_chargeback_bundles_from_quota(
    items: list[GlobalChargebackQuota],
) -> list[RegionalChargebackBundle]:
    out: list[RegionalChargebackBundle] = []
    for item in items:
        derived = new_regional_chargeback_bundle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_regional_chargeback_bundle(item: RegionalChargebackBundle) -> str:
    return global_chargeback_quota_bucket(item.net_total())
