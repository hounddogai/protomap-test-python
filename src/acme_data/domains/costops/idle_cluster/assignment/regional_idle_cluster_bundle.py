"""Regional idle cluster bundles: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalIdleClusterBundleStatus(StrEnum):
    """Where a regional idle cluster bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalIdleClusterBundle:
    """One regional idle cluster bundle, with what the planners need to act on it."""

    code: str
    name: str
    currency: str
    label: str
    reviewer: str
    attempts: int
    rate: float
    checksum: str
    minimum: float
    active: bool
    ratio: float
    status: RegionalIdleClusterBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalIdleClusterBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalIdleClusterBundleStatus) -> bool:
        match self.status:
            case RegionalIdleClusterBundleStatus.NEW:
                return next_ == RegionalIdleClusterBundleStatus.DONE or next_ == RegionalIdleClusterBundleStatus.FAILED
            case RegionalIdleClusterBundleStatus.QUEUED:
                return next_ == RegionalIdleClusterBundleStatus.RUNNING or next_ == RegionalIdleClusterBundleStatus.DONE
            case RegionalIdleClusterBundleStatus.RUNNING:
                match next_:
                    case RegionalIdleClusterBundleStatus.DONE | RegionalIdleClusterBundleStatus.FAILED:
                        return True
                return False
            case RegionalIdleClusterBundleStatus.DONE:
                match next_:
                    case RegionalIdleClusterBundleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalIdleClusterBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional idle cluster bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_load(self) -> float:
        return round(float(self.attempts) * self.rate, 2)

    def copy(self) -> RegionalIdleClusterBundle:
        return RegionalIdleClusterBundle(
            code=self.code,
            name=self.name,
            currency=self.currency,
            label=self.label,
            reviewer=self.reviewer,
            attempts=self.attempts,
            rate=self.rate,
            checksum=self.checksum,
            minimum=self.minimum,
            active=self.active,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_idle_cluster_bundle(code: str, name: str) -> RegionalIdleClusterBundle:
    """Starts a regional idle cluster bundle in status new."""
    return RegionalIdleClusterBundle(
        code=code,
        name=name,
        currency="",
        label="",
        reviewer="",
        attempts=0,
        rate=0.0,
        checksum="",
        minimum=0.0,
        active=False,
        ratio=0.0,
        status=RegionalIdleClusterBundleStatus.NEW,
    )


class RegionalIdleClusterBundleRule(Protocol):
    """A rule a regional idle cluster bundle must pass. Check returns its problems, or none."""

    def check(self, item: RegionalIdleClusterBundle) -> list[str]: ...


@dataclass
class RegionalIdleClusterBundleCodeLengthRule:
    max_length: int

    def check(self, item: RegionalIdleClusterBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalIdleClusterBundleLabelLengthRule:
    max_length: int

    def check(self, item: RegionalIdleClusterBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalIdleClusterBundleAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalIdleClusterBundle) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalIdleClusterBundleRequiredCurrencyRule:
    message: str

    def check(self, item: RegionalIdleClusterBundle) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalIdleClusterBundleValidator:
    """Runs every rule of a regional idle cluster bundle."""

    rules: list[RegionalIdleClusterBundleRule]

    def validate(self, item: RegionalIdleClusterBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalIdleClusterBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalIdleClusterBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_idle_cluster_bundle_validator() -> RegionalIdleClusterBundleValidator:
    return RegionalIdleClusterBundleValidator(
        rules=[RegionalIdleClusterBundleCodeLengthRule(max_length=16), RegionalIdleClusterBundleLabelLengthRule(max_length=32), RegionalIdleClusterBundleAttemptsRangeRule(min=3600, max=86400), RegionalIdleClusterBundleRequiredCurrencyRule(message="regional idle cluster bundle needs an entry")],
    )


class RegionalIdleClusterBundleStore(Protocol):
    """Keeps regional idle cluster bundles by code."""

    def find(self, code: str) -> RegionalIdleClusterBundle | None: ...

    def save(self, item: RegionalIdleClusterBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalIdleClusterBundle]: ...


@dataclass
class MemoryRegionalIdleClusterBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalIdleClusterBundle]
    order: list[str]

    def find(self, code: str) -> RegionalIdleClusterBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalIdleClusterBundle) -> None:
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

    def list(self) -> list[RegionalIdleClusterBundle]:
        out: list[RegionalIdleClusterBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_idle_cluster_bundle_store() -> RegionalIdleClusterBundleStore:
    return MemoryRegionalIdleClusterBundleStore(items={}, order=[])


@dataclass
class CachedRegionalIdleClusterBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalIdleClusterBundleStore
    entries: dict[str, RegionalIdleClusterBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalIdleClusterBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalIdleClusterBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalIdleClusterBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalIdleClusterBundle]:
        return self.inner.list()


def new_cached_regional_idle_cluster_bundle_store(
    inner: MemoryRegionalIdleClusterBundleStore,
    ttl: int,
    clock: Clock,
) -> RegionalIdleClusterBundleStore:
    return CachedRegionalIdleClusterBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalIdleClusterBundleQuery:
    """Selects regional idle cluster bundles. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalIdleClusterBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalIdleClusterBundle]) -> list[RegionalIdleClusterBundle]:
        matched: list[RegionalIdleClusterBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_idle_cluster_bundles(
    store: RegionalIdleClusterBundleStore,
    query: RegionalIdleClusterBundleQuery,
) -> list[RegionalIdleClusterBundle]:
    return query.apply(store.list())


class RegionalIdleClusterBundleModifier(Protocol):
    """One step of the regional idle cluster bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalIdleClusterBundle, value: float) -> float: ...


@dataclass
class CapRegionalIdleClusterBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalIdleClusterBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRegionalIdleClusterBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalIdleClusterBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalIdleClusterBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalIdleClusterBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalIdleClusterBundleEngine:
    """Runs the regional idle cluster bundle steps in order and keeps a trace of each."""

    steps: list[RegionalIdleClusterBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalIdleClusterBundle) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalIdleClusterBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_idle_cluster_bundle_engine(flags: Registry) -> RegionalIdleClusterBundleEngine:
    return RegionalIdleClusterBundleEngine(
        steps=[CapRegionalIdleClusterBundleAdjuster(cap=17594.0), FlaggedRegionalIdleClusterBundleAdjuster(flags=flags, flag="regional-idle-cluster-bundle-legacy", percent=-8.8), MinimumRegionalIdleClusterBundleAdjuster(minimum=14.2)],
        trace=[],
        floor=1.2,
        ceiling=88557.2,
    )


@dataclass
class RegionalIdleClusterBundleView:
    """How screens and exports show a regional idle cluster bundle."""

    code: str
    name: str
    currency: str
    label_text: str
    reviewer: str
    attempts: str
    rate: str
    checksum: str
    minimum_text: str
    active: str
    ratio: str
    status_label: str


def to_regional_idle_cluster_bundle_view(item: RegionalIdleClusterBundle) -> RegionalIdleClusterBundleView:
    return RegionalIdleClusterBundleView(
        code=item.code,
        name=truncate(item.name, 40),
        currency=item.currency,
        label_text=item.label,
        reviewer=item.reviewer,
        attempts=str(item.attempts),
        rate=format(item.rate, ".2f"),
        checksum=item.checksum,
        minimum_text=format(item.minimum, ".2f"),
        active=f"{item.active}",
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_idle_cluster_bundle_views(
    items: list[RegionalIdleClusterBundle],
) -> list[RegionalIdleClusterBundleView]:
    views: list[RegionalIdleClusterBundleView] = []
    for item in items:
        views.append(to_regional_idle_cluster_bundle_view(item))
    return views


def sum_regional_idle_cluster_bundle_view(view: RegionalIdleClusterBundleView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_rate = float(view.rate)
    parsed_minimum = float(view.minimum_text)
    return float(parsed_attempts) + parsed_rate + parsed_minimum


def merge_regional_idle_cluster_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_idle_cluster_bundle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
