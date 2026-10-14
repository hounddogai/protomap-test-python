"""Weighted exposure bundles: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.metric_digest.fallback_metric_plan import (
    classify_fallback_metric_plan,
)
from acme_data.domains.experimentation.metric.metric_digest.seasonal_metric_profile import SeasonalMetricProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class WeightedExposureBundleStatus(StrEnum):
    """Where a weighted exposure bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedExposureBundle:
    """The record of a weighted exposure bundle and its current status."""

    code: str
    name: str
    contact_email: str
    active: bool
    cost: float
    score: float
    status: WeightedExposureBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExposureBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedExposureBundleStatus) -> bool:
        match self.status:
            case WeightedExposureBundleStatus.NEW:
                return next_ == WeightedExposureBundleStatus.DONE or next_ == WeightedExposureBundleStatus.FAILED
            case WeightedExposureBundleStatus.QUEUED:
                match next_:
                    case WeightedExposureBundleStatus.DONE | WeightedExposureBundleStatus.FAILED:
                        return True
                return False
            case WeightedExposureBundleStatus.RUNNING:
                match next_:
                    case WeightedExposureBundleStatus.DONE:
                        return True
                return False
            case WeightedExposureBundleStatus.DONE:
                match next_:
                    case WeightedExposureBundleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExposureBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted exposure bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted exposure bundle'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.score - self.cost, 2)

    def copy(self) -> WeightedExposureBundle:
        return WeightedExposureBundle(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            active=self.active,
            cost=self.cost,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_exposure_bundle(code: str, name: str) -> WeightedExposureBundle:
    """Starts a weighted exposure bundle in status new."""
    return WeightedExposureBundle(
        code=code,
        name=name,
        contact_email="",
        active=False,
        cost=0.0,
        score=0.0,
        status=WeightedExposureBundleStatus.NEW,
    )


class WeightedExposureBundleRule(Protocol):
    """A rule a weighted exposure bundle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExposureBundle) -> list[str]: ...


@dataclass
class WeightedExposureBundleContactEmailLengthRule:
    max_length: int

    def check(self, item: WeightedExposureBundle) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExposureBundleAllowedNameRule:
    allowed: list[str]

    def check(self, item: WeightedExposureBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class WeightedExposureBundleScoreRangeRule:
    min: float
    max: float

    def check(self, item: WeightedExposureBundle) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedExposureBundleNameLengthRule:
    max_length: int

    def check(self, item: WeightedExposureBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExposureBundleValidator:
    """Runs every rule of a weighted exposure bundle."""

    rules: list[WeightedExposureBundleRule]

    def validate(self, item: WeightedExposureBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedExposureBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExposureBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_exposure_bundle_validator() -> WeightedExposureBundleValidator:
    return WeightedExposureBundleValidator(
        rules=[WeightedExposureBundleContactEmailLengthRule(max_length=3600), WeightedExposureBundleAllowedNameRule(allowed=["batched", "lenient"]), WeightedExposureBundleScoreRangeRule(min=6.0, max=2389.5), WeightedExposureBundleNameLengthRule(max_length=86400)],
    )


class WeightedExposureBundleStore(Protocol):
    """Keeps weighted exposure bundles by code."""

    def find(self, code: str) -> WeightedExposureBundle | None: ...

    def save(self, item: WeightedExposureBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExposureBundle]: ...


@dataclass
class MemoryWeightedExposureBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExposureBundle]
    order: list[str]

    def find(self, code: str) -> WeightedExposureBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExposureBundle) -> None:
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

    def list(self) -> list[WeightedExposureBundle]:
        out: list[WeightedExposureBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_exposure_bundle_store() -> WeightedExposureBundleStore:
    return MemoryWeightedExposureBundleStore(items={}, order=[])


@dataclass
class CachedWeightedExposureBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExposureBundleStore
    entries: dict[str, WeightedExposureBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExposureBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExposureBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExposureBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExposureBundle]:
        return self.inner.list()


def new_cached_weighted_exposure_bundle_store(
    inner: MemoryWeightedExposureBundleStore,
    ttl: int,
    clock: Clock,
) -> WeightedExposureBundleStore:
    return CachedWeightedExposureBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExposureBundleQuery:
    """Selects weighted exposure bundles. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExposureBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExposureBundle]) -> list[WeightedExposureBundle]:
        matched: list[WeightedExposureBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_exposure_bundles(
    store: WeightedExposureBundleStore,
    query: WeightedExposureBundleQuery,
) -> list[WeightedExposureBundle]:
    return query.apply(store.list())


class WeightedExposureBundleModifier(Protocol):
    """One step of the weighted exposure bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExposureBundle, value: float) -> float: ...


@dataclass
class CapWeightedExposureBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedExposureBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWeightedExposureBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedExposureBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameWeightedExposureBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: WeightedExposureBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedExposureBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedExposureBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedExposureBundleEngine:
    """Runs the weighted exposure bundle steps in order and keeps a trace of each."""

    steps: list[WeightedExposureBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedExposureBundle) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedExposureBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_exposure_bundle_engine(flags: Registry) -> WeightedExposureBundleEngine:
    return WeightedExposureBundleEngine(
        steps=[CapWeightedExposureBundleAdjuster(cap=12262.0), FlaggedWeightedExposureBundleAdjuster(flags=flags, flag="weighted-exposure-bundle-capped", percent=-5.4), NameWeightedExposureBundleAdjuster(factors={"south": 1.05, "central": 0.96}), TieredWeightedExposureBundleAdjuster(bounds=[2110.0, 2923.0], rates=[0.89, 0.97])],
        trace=[],
        floor=0.8,
        ceiling=14118.1,
    )


@dataclass
class WeightedExposureBundleView:
    """How screens and exports show a weighted exposure bundle."""

    code: str
    name: str
    contact_email_text: str
    active: str
    cost: str
    score: str
    status_label: str


def to_weighted_exposure_bundle_view(item: WeightedExposureBundle) -> WeightedExposureBundleView:
    return WeightedExposureBundleView(
        code=truncate(item.code, 64),
        name=item.name,
        contact_email_text=truncate(item.contact_email, 80),
        active=f"{item.active}",
        cost=format(item.cost, ".2f"),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_exposure_bundle_views(items: list[WeightedExposureBundle]) -> list[WeightedExposureBundleView]:
    views: list[WeightedExposureBundleView] = []
    for item in items:
        views.append(to_weighted_exposure_bundle_view(item))
    return views


def sum_weighted_exposure_bundle_view(view: WeightedExposureBundleView) -> float:
    parsed_cost = float(view.cost)
    parsed_score = float(view.score)
    return parsed_cost + parsed_score


def weighted_exposure_bundle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_weighted_exposure_bundle_code(code: str) -> str:
    """Puts a weighted exposure bundle code in its canonical WEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WEB-"):
        return clean
    return f"WEB-{clean.replace(' ', '-')}"


def summarize_seasonal_metric_profiles_for_bundle(items: list[SeasonalMetricProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_exposure_bundles_from_profile(
    items: list[SeasonalMetricProfile],
) -> list[WeightedExposureBundle]:
    out: list[WeightedExposureBundle] = []
    for item in items:
        derived = new_weighted_exposure_bundle(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_weighted_exposure_bundle(item: WeightedExposureBundle) -> str:
    return classify_fallback_metric_plan(item.net_exposure())
