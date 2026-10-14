"""Domain bundles: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainBundleStatus(StrEnum):
    """Where a domain bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DomainBundle:
    """A domain bundle. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    source: str
    bytes_scanned: int
    freshness_hours: int
    maximum: float
    created_at: int
    timezone: str
    ratio: float
    status: DomainBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DomainBundleStatus) -> bool:
        match self.status:
            case DomainBundleStatus.PROPOSED:
                match next_:
                    case DomainBundleStatus.APPROVED | DomainBundleStatus.WITHDRAWN:
                        return True
                return False
            case DomainBundleStatus.APPROVED:
                return next_ == DomainBundleStatus.REJECTED
            case DomainBundleStatus.REJECTED:
                match next_:
                    case DomainBundleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DomainBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.bytes_scanned) - float(self.freshness_hours), 2)

    def copy(self) -> DomainBundle:
        return DomainBundle(
            code=self.code,
            label=self.label,
            version=self.version,
            source=self.source,
            bytes_scanned=self.bytes_scanned,
            freshness_hours=self.freshness_hours,
            maximum=self.maximum,
            created_at=self.created_at,
            timezone=self.timezone,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_domain_bundle(code: str, label: str) -> DomainBundle:
    """Starts a domain bundle in status proposed."""
    return DomainBundle(
        code=code,
        label=label,
        version=0,
        source="",
        bytes_scanned=0,
        freshness_hours=0,
        maximum=0.0,
        created_at=0,
        timezone="",
        ratio=0.0,
        status=DomainBundleStatus.PROPOSED,
    )


class DomainBundleRule(Protocol):
    """A rule a domain bundle must pass. Check returns its problems, or none."""

    def check(self, item: DomainBundle) -> list[str]: ...


@dataclass
class DomainBundleSourceLengthRule:
    max_length: int

    def check(self, item: DomainBundle) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainBundleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: DomainBundle) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainBundleRequiredTimezoneRule:
    message: str

    def check(self, item: DomainBundle) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainBundleVersionRangeRule:
    min: int
    max: int

    def check(self, item: DomainBundle) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class DomainBundleValidator:
    """Runs every rule of a domain bundle."""

    rules: list[DomainBundleRule]

    def validate(self, item: DomainBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_bundle_validator() -> DomainBundleValidator:
    return DomainBundleValidator(
        rules=[DomainBundleSourceLengthRule(max_length=86400), DomainBundleFreshnessHoursRangeRule(min=16, max=16), DomainBundleRequiredTimezoneRule(message="domain bundle needs an entry"), DomainBundleVersionRangeRule(min=80, max=255)],
    )


class DomainBundleStore(Protocol):
    """Keeps domain bundles by code."""

    def find(self, code: str) -> DomainBundle | None: ...

    def save(self, item: DomainBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainBundle]: ...


@dataclass
class MemoryDomainBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainBundle]
    order: list[str]

    def find(self, code: str) -> DomainBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainBundle) -> None:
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

    def list(self) -> list[DomainBundle]:
        out: list[DomainBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_bundle_store() -> DomainBundleStore:
    return MemoryDomainBundleStore(items={}, order=[])


@dataclass
class CachedDomainBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainBundleStore
    entries: dict[str, DomainBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainBundle]:
        return self.inner.list()


def new_cached_domain_bundle_store(inner: MemoryDomainBundleStore, ttl: int, clock: Clock) -> DomainBundleStore:
    return CachedDomainBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainBundleQuery:
    """Selects domain bundles. Empty fields match all."""

    source: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainBundle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainBundle]) -> list[DomainBundle]:
        matched: list[DomainBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_bundles(store: DomainBundleStore, query: DomainBundleQuery) -> list[DomainBundle]:
    return query.apply(store.list())


class DomainBundleFactor(Protocol):
    """One step of the domain bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainBundle, value: float) -> float: ...


@dataclass
class DomainBundleCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: DomainBundle, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentDomainBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDomainBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDomainBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceDomainBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DomainBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDomainBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DomainBundleEngine:
    """Runs the domain bundle steps in order and keeps a trace of each."""

    steps: list[DomainBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DomainBundle) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_domain_bundle_engine(flags: Registry) -> DomainBundleEngine:
    return DomainBundleEngine(
        steps=[DomainBundleCreatedAtOffsetAdjuster(weight=0.48), PercentDomainBundleAdjuster(percent=-3.3), MinimumDomainBundleAdjuster(minimum=36.1), TieredDomainBundleAdjuster(bounds=[60.0, 5681.0], rates=[0.92, 0.88]), SourceDomainBundleAdjuster(factors={"east": 0.74, "central": 0.76, "retail": 1.34}), FlaggedDomainBundleAdjuster(flags=flags, flag="domain-bundle-legacy", percent=-1.4)],
        trace=[],
        floor=4.7,
        ceiling=30961.0,
    )


@dataclass
class DomainBundleView:
    """How screens and exports show a domain bundle."""

    code_text: str
    label: str
    version: str
    source: str
    bytes_scanned: str
    freshness_hours_text: str
    maximum_text: str
    created_at: str
    timezone: str
    ratio_text: str
    status_label: str


def to_domain_bundle_view(item: DomainBundle) -> DomainBundleView:
    return DomainBundleView(
        code_text=item.code,
        label=truncate(item.label, 40),
        version=str(item.version),
        source=item.source,
        bytes_scanned=str(item.bytes_scanned),
        freshness_hours_text=str(item.freshness_hours),
        maximum_text=format(item.maximum, ".2f"),
        created_at=str(item.created_at),
        timezone=truncate(item.timezone, 40),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_domain_bundle_views(items: list[DomainBundle]) -> list[DomainBundleView]:
    views: list[DomainBundleView] = []
    for item in items:
        views.append(to_domain_bundle_view(item))
    return views


def sum_domain_bundle_view(view: DomainBundleView) -> float:
    parsed_version = int(view.version)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_version) + float(parsed_bytes_scanned) + float(parsed_freshness_hours)


@dataclass
class DomainBundleReport:
    """Totals of domain bundles by source."""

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


def build_domain_bundle_report(title: str, items: list[DomainBundle], clock: Clock) -> DomainBundleReport:
    groups: dict[str, list[DomainBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return DomainBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DomainBundleService:
    """Moves domain bundles through their life cycle and keeps a journal of what it did."""

    store: DomainBundleStore
    validator: DomainBundleValidator
    clock: Clock
    journal: list[str]
    engine: DomainBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainBundleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainBundleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain bundle {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_domain_bundle_service(store: DomainBundleStore, clock: Clock, flags: Registry) -> DomainBundleService:
    return DomainBundleService(
        store=store,
        validator=default_domain_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_bundle_engine(flags),
    )


def domain_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27306.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27306.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_domain_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_domain_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_domain_bundle(score: float) -> str:
    """Names the band a domain bundle score falls in."""
    if score < 31.5:
        return "ok"
    if score < 39.3:
        return "critical"
    if score < 39.8:
        return "high"
    if score < 62.1:
        return "low"
    return "minimal"
