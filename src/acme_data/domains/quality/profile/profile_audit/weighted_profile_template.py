"""Weighted profile templates: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedProfileTemplateStatus(StrEnum):
    """Where a weighted profile template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedProfileTemplate:
    """A weighted profile template as the profile team keeps it."""

    code: str
    name: str
    channel: str
    phone: str
    region: str
    maximum: float
    owner_id: str
    status: WeightedProfileTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedProfileTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedProfileTemplateStatus) -> bool:
        match self.status:
            case WeightedProfileTemplateStatus.REQUESTED:
                return next_ == WeightedProfileTemplateStatus.REVOKED or next_ == WeightedProfileTemplateStatus.EXPIRED
            case WeightedProfileTemplateStatus.GRANTED:
                match next_:
                    case WeightedProfileTemplateStatus.EXPIRED:
                        return True
                return False
            case WeightedProfileTemplateStatus.REVOKED:
                match next_:
                    case WeightedProfileTemplateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedProfileTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted profile template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> WeightedProfileTemplate:
        return WeightedProfileTemplate(
            code=self.code,
            name=self.name,
            channel=self.channel,
            phone=self.phone,
            region=self.region,
            maximum=self.maximum,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_profile_template(code: str, name: str) -> WeightedProfileTemplate:
    """Starts a weighted profile template in status requested."""
    return WeightedProfileTemplate(
        code=code,
        name=name,
        channel="",
        phone="",
        region="",
        maximum=0.0,
        owner_id="",
        status=WeightedProfileTemplateStatus.REQUESTED,
    )


class WeightedProfileTemplateStore(Protocol):
    """Keeps weighted profile templates by code."""

    def find(self, code: str) -> WeightedProfileTemplate | None: ...

    def save(self, item: WeightedProfileTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedProfileTemplate]: ...


@dataclass
class MemoryWeightedProfileTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedProfileTemplate]
    order: list[str]

    def find(self, code: str) -> WeightedProfileTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedProfileTemplate) -> None:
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

    def list(self) -> list[WeightedProfileTemplate]:
        out: list[WeightedProfileTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_profile_template_store() -> WeightedProfileTemplateStore:
    return MemoryWeightedProfileTemplateStore(items={}, order=[])


@dataclass
class CachedWeightedProfileTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedProfileTemplateStore
    entries: dict[str, WeightedProfileTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedProfileTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedProfileTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedProfileTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedProfileTemplate]:
        return self.inner.list()


def new_cached_weighted_profile_template_store(
    inner: MemoryWeightedProfileTemplateStore,
    ttl: int,
    clock: Clock,
) -> WeightedProfileTemplateStore:
    return CachedWeightedProfileTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedProfileTemplateQuery:
    """Selects weighted profile templates. Empty fields match all."""

    channel: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedProfileTemplate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedProfileTemplate]) -> list[WeightedProfileTemplate]:
        matched: list[WeightedProfileTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_profile_templates(
    store: WeightedProfileTemplateStore,
    query: WeightedProfileTemplateQuery,
) -> list[WeightedProfileTemplate]:
    return query.apply(store.list())


class WeightedProfileTemplateStep(Protocol):
    """One step of the weighted profile template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedProfileTemplate, value: float) -> float: ...


@dataclass
class WeightedProfileTemplateMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: WeightedProfileTemplate, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class FlaggedWeightedProfileTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedProfileTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWeightedProfileTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedProfileTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedProfileTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedProfileTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredWeightedProfileTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedProfileTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedProfileTemplateEngine:
    """Runs the weighted profile template steps in order and keeps a trace of each."""

    steps: list[WeightedProfileTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedProfileTemplate) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedProfileTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_profile_template_engine(flags: Registry) -> WeightedProfileTemplateEngine:
    return WeightedProfileTemplateEngine(
        steps=[WeightedProfileTemplateMaximumOffsetAdjuster(weight=0.46), FlaggedWeightedProfileTemplateAdjuster(flags=flags, flag="weighted-profile-template-legacy", percent=4.5), PercentWeightedProfileTemplateAdjuster(percent=2.8), CapWeightedProfileTemplateAdjuster(cap=6184.0), TieredWeightedProfileTemplateAdjuster(bounds=[2888.0, 6327.0, 8499.0], rates=[1.15, 1.08, 1.03])],
        trace=[],
        floor=0.4,
        ceiling=59920.0,
    )


@dataclass
class WeightedProfileTemplateReport:
    """Totals of weighted profile templates by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_weighted_profile_template_report(
    title: str,
    items: list[WeightedProfileTemplate],
    clock: Clock,
) -> WeightedProfileTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedProfileTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_profile_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_weighted_profile_template_code(code: str) -> str:
    """Puts a weighted profile template code in its canonical WPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPT-"):
        return clean
    return f"WPT-{clean.replace(' ', '-')}"
