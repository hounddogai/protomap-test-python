"""Storage tier bundles: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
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


class StorageTierBundleStatus(StrEnum):
    """Where a storage tier bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StorageTierBundle:
    """The record of a storage tier bundle and its current status."""

    code: str
    name: str
    archived: bool
    tags: list[str]
    sample_rate: float
    status: StorageTierBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StorageTierBundleStatus) -> bool:
        match self.status:
            case StorageTierBundleStatus.PROPOSED:
                match next_:
                    case StorageTierBundleStatus.APPROVED:
                        return True
                return False
            case StorageTierBundleStatus.APPROVED:
                return next_ == StorageTierBundleStatus.REJECTED or next_ == StorageTierBundleStatus.WITHDRAWN
            case StorageTierBundleStatus.REJECTED:
                return next_ == StorageTierBundleStatus.WITHDRAWN
        return False

    def move_to(self, next_: StorageTierBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> StorageTierBundle:
        return StorageTierBundle(
            code=self.code,
            name=self.name,
            archived=self.archived,
            tags=self.tags,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_storage_tier_bundle(code: str, name: str) -> StorageTierBundle:
    """Starts a storage tier bundle in status proposed."""
    return StorageTierBundle(
        code=code,
        name=name,
        archived=False,
        tags=[],
        sample_rate=0.0,
        status=StorageTierBundleStatus.PROPOSED,
    )


class StorageTierBundleRule(Protocol):
    """A rule a storage tier bundle must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierBundle) -> list[str]: ...


@dataclass
class StorageTierBundleCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierBundleRequiredCodeRule:
    message: str

    def check(self, item: StorageTierBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierBundleArchivedGuardRule:
    limit: float

    def check(self, item: StorageTierBundle) -> list[str]:
        if item.archived and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while archived"]
        return []


@dataclass
class StorageTierBundleNameLengthRule:
    max_length: int

    def check(self, item: StorageTierBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierBundleRequiredNameRule:
    message: str

    def check(self, item: StorageTierBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierBundleAllowedNameRule:
    allowed: list[str]

    def check(self, item: StorageTierBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class StorageTierBundleValidator:
    """Runs every rule of a storage tier bundle."""

    rules: list[StorageTierBundleRule]

    def validate(self, item: StorageTierBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_bundle_validator() -> StorageTierBundleValidator:
    return StorageTierBundleValidator(
        rules=[StorageTierBundleCodeLengthRule(max_length=3600), StorageTierBundleRequiredCodeRule(message="storage tier bundle needs this field"), StorageTierBundleArchivedGuardRule(limit=4.8), StorageTierBundleNameLengthRule(max_length=80), StorageTierBundleRequiredNameRule(message="storage tier bundle needs this field"), StorageTierBundleAllowedNameRule(allowed=["weighted", "seasonal"])],
    )


class StorageTierBundleStore(Protocol):
    """Keeps storage tier bundles by code."""

    def find(self, code: str) -> StorageTierBundle | None: ...

    def save(self, item: StorageTierBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierBundle]: ...


@dataclass
class MemoryStorageTierBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierBundle]
    order: list[str]

    def find(self, code: str) -> StorageTierBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierBundle) -> None:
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

    def list(self) -> list[StorageTierBundle]:
        out: list[StorageTierBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_bundle_store() -> StorageTierBundleStore:
    return MemoryStorageTierBundleStore(items={}, order=[])


@dataclass
class CachedStorageTierBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierBundleStore
    entries: dict[str, StorageTierBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierBundle]:
        return self.inner.list()


def new_cached_storage_tier_bundle_store(
    inner: MemoryStorageTierBundleStore,
    ttl: int,
    clock: Clock,
) -> StorageTierBundleStore:
    return CachedStorageTierBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierBundleQuery:
    """Selects storage tier bundles. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierBundle]) -> list[StorageTierBundle]:
        matched: list[StorageTierBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_bundles(
    store: StorageTierBundleStore,
    query: StorageTierBundleQuery,
) -> list[StorageTierBundle]:
    return query.apply(store.list())


class StorageTierBundleFactor(Protocol):
    """One step of the storage tier bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierBundle, value: float) -> float: ...


@dataclass
class PercentStorageTierBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStorageTierBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumStorageTierBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StorageTierBundleSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: StorageTierBundle, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedStorageTierBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStorageTierBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierBundleEngine:
    """Runs the storage tier bundle steps in order and keeps a trace of each."""

    steps: list[StorageTierBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StorageTierBundle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_storage_tier_bundle_engine(flags: Registry) -> StorageTierBundleEngine:
    return StorageTierBundleEngine(
        steps=[PercentStorageTierBundleAdjuster(percent=20.5), RoundingStorageTierBundleAdjuster(step=0.25), MinimumStorageTierBundleAdjuster(minimum=24.6), StorageTierBundleSampleRateOffsetAdjuster(weight=0.84), FlaggedStorageTierBundleAdjuster(flags=flags, flag="storage-tier-bundle-weighted", percent=1.1), TieredStorageTierBundleAdjuster(bounds=[345.0, 2197.0, 2570.0, 5413.0], rates=[1.02, 1.1, 1.06, 0.93])],
        trace=[],
        floor=3.0,
        ceiling=63766.0,
    )


@dataclass
class StorageTierBundleView:
    """How screens and exports show a storage tier bundle."""

    code: str
    name: str
    archived: str
    sample_rate: str
    status_label: str


def to_storage_tier_bundle_view(item: StorageTierBundle) -> StorageTierBundleView:
    return StorageTierBundleView(
        code=item.code,
        name=truncate(item.name, 64),
        archived=f"{item.archived}",
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_bundle_views(items: list[StorageTierBundle]) -> list[StorageTierBundleView]:
    views: list[StorageTierBundleView] = []
    for item in items:
        views.append(to_storage_tier_bundle_view(item))
    return views


def sum_storage_tier_bundle_view(view: StorageTierBundleView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    return parsed_sample_rate


@dataclass
class StorageTierBundleReport:
    """Totals of storage tier bundles by name."""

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


def build_storage_tier_bundle_report(
    title: str,
    items: list[StorageTierBundle],
    clock: Clock,
) -> StorageTierBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StorageTierBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StorageTierBundleDesk:
    """Moves storage tier bundles through their life cycle and keeps a journal of what it did."""

    store: StorageTierBundleStore
    validator: StorageTierBundleValidator
    clock: Clock
    journal: list[str]
    engine: StorageTierBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierBundleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierBundleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier bundle {code} not found")
        result = self.engine.price(item)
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


def new_storage_tier_bundle_desk(
    store: StorageTierBundleStore,
    clock: Clock,
    flags: Registry,
) -> StorageTierBundleDesk:
    return StorageTierBundleDesk(
        store=store,
        validator=default_storage_tier_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_storage_tier_bundle_engine(flags),
    )


def storage_tier_bundle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def storage_tier_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
