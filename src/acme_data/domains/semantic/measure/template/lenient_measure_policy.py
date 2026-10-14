"""Lenient measure policies: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class LenientMeasurePolicyStatus(StrEnum):
    """Where a lenient measure policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientMeasurePolicy:
    """One lenient measure policy, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    archived: bool
    contact_email: str
    freshness_hours: int
    status: LenientMeasurePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMeasurePolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientMeasurePolicyStatus) -> bool:
        match self.status:
            case LenientMeasurePolicyStatus.PROPOSED:
                match next_:
                    case LenientMeasurePolicyStatus.REJECTED | LenientMeasurePolicyStatus.WITHDRAWN:
                        return True
                return False
            case LenientMeasurePolicyStatus.APPROVED:
                match next_:
                    case LenientMeasurePolicyStatus.WITHDRAWN:
                        return True
                return False
            case LenientMeasurePolicyStatus.REJECTED:
                match next_:
                    case LenientMeasurePolicyStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMeasurePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient measure policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_load(self) -> float:
        return round(self.drift + float(self.freshness_hours), 2)

    def copy(self) -> LenientMeasurePolicy:
        return LenientMeasurePolicy(
            code=self.code,
            name=self.name,
            drift=self.drift,
            archived=self.archived,
            contact_email=self.contact_email,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_measure_policy(code: str, name: str) -> LenientMeasurePolicy:
    """Starts a lenient measure policy in status proposed."""
    return LenientMeasurePolicy(
        code=code,
        name=name,
        drift=0.0,
        archived=False,
        contact_email="",
        freshness_hours=0,
        status=LenientMeasurePolicyStatus.PROPOSED,
    )


class LenientMeasurePolicyStore(Protocol):
    """Keeps lenient measure policies by code."""

    def find(self, code: str) -> LenientMeasurePolicy | None: ...

    def save(self, item: LenientMeasurePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMeasurePolicy]: ...


@dataclass
class MemoryLenientMeasurePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMeasurePolicy]
    order: list[str]

    def find(self, code: str) -> LenientMeasurePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMeasurePolicy) -> None:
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

    def list(self) -> list[LenientMeasurePolicy]:
        out: list[LenientMeasurePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_measure_policy_store() -> LenientMeasurePolicyStore:
    return MemoryLenientMeasurePolicyStore(items={}, order=[])


@dataclass
class CachedLenientMeasurePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMeasurePolicyStore
    entries: dict[str, LenientMeasurePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMeasurePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMeasurePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMeasurePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMeasurePolicy]:
        return self.inner.list()


def new_cached_lenient_measure_policy_store(
    inner: MemoryLenientMeasurePolicyStore,
    ttl: int,
    clock: Clock,
) -> LenientMeasurePolicyStore:
    return CachedLenientMeasurePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMeasurePolicyQuery:
    """Selects lenient measure policies. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMeasurePolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMeasurePolicy]) -> list[LenientMeasurePolicy]:
        matched: list[LenientMeasurePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_measure_policies(
    store: LenientMeasurePolicyStore,
    query: LenientMeasurePolicyQuery,
) -> list[LenientMeasurePolicy]:
    return query.apply(store.list())


class LenientMeasurePolicyModifier(Protocol):
    """One step of the lenient measure policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientMeasurePolicy, value: float) -> float: ...


@dataclass
class RoundingLenientMeasurePolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientMeasurePolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLenientMeasurePolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientMeasurePolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientMeasurePolicyFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: LenientMeasurePolicy, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class LenientMeasurePolicyEngine:
    """Runs the lenient measure policy steps in order and keeps a trace of each."""

    steps: list[LenientMeasurePolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientMeasurePolicy) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[LenientMeasurePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_measure_policy_engine() -> LenientMeasurePolicyEngine:
    return LenientMeasurePolicyEngine(
        steps=[RoundingLenientMeasurePolicyAdjuster(step=0.5), TieredLenientMeasurePolicyAdjuster(bounds=[155.0, 4684.0], rates=[1.14, 1.0]), LenientMeasurePolicyFreshnessHoursOffsetAdjuster(weight=0.07)],
        trace=[],
        floor=4.9,
        ceiling=52812.2,
    )


@dataclass
class LenientMeasurePolicyView:
    """How screens and exports show a lenient measure policy."""

    code: str
    name: str
    drift: str
    archived_text: str
    contact_email: str
    freshness_hours: str
    status_label: str


def to_lenient_measure_policy_view(item: LenientMeasurePolicy) -> LenientMeasurePolicyView:
    return LenientMeasurePolicyView(
        code=truncate(item.code, 80),
        name=item.name,
        drift=format(item.drift, ".2f"),
        archived_text=f"{item.archived}",
        contact_email=item.contact_email,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_measure_policy_views(items: list[LenientMeasurePolicy]) -> list[LenientMeasurePolicyView]:
    views: list[LenientMeasurePolicyView] = []
    for item in items:
        views.append(to_lenient_measure_policy_view(item))
    return views


def sum_lenient_measure_policy_view(view: LenientMeasurePolicyView) -> float:
    parsed_drift = float(view.drift)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_drift + float(parsed_freshness_hours)


def classify_lenient_measure_policy(score: float) -> str:
    """Names the band a lenient measure policy score falls in."""
    if score < 13.1:
        return "ok"
    if score < 17.5:
        return "critical"
    if score < 49.7:
        return "minimal"
    if score < 65.1:
        return "low"
    return "elevated"


def normalize_lenient_measure_policy_code(code: str) -> str:
    """Puts a lenient measure policy code in its canonical LMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMP-"):
        return clean
    return f"LMP-{clean.replace(' ', '-')}"


def lenient_measure_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_lenient_measure_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
