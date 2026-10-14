"""Mapping bundles: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.policy.throttle_ledger import classify_throttle_ledger
from acme_data.domains.ingestion.throttle.policy.throttle_policy import ThrottlePolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MappingBundleStatus(StrEnum):
    """Where a mapping bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MappingBundle:
    """A mapping bundle. Its code is unique within a tenant."""

    code: str
    title: str
    drift: float
    visible: bool
    score: float
    updated_at: int
    freshness_hours: int
    label: str
    unit: str
    status: MappingBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MappingBundleStatus) -> bool:
        match self.status:
            case MappingBundleStatus.REQUESTED:
                return next_ == MappingBundleStatus.GRANTED or next_ == MappingBundleStatus.REVOKED
            case MappingBundleStatus.GRANTED:
                match next_:
                    case MappingBundleStatus.REVOKED | MappingBundleStatus.EXPIRED:
                        return True
                return False
            case MappingBundleStatus.REVOKED:
                match next_:
                    case MappingBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(float(self.freshness_hours) - self.score, 2)

    def copy(self) -> MappingBundle:
        return MappingBundle(
            code=self.code,
            title=self.title,
            drift=self.drift,
            visible=self.visible,
            score=self.score,
            updated_at=self.updated_at,
            freshness_hours=self.freshness_hours,
            label=self.label,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_mapping_bundle(code: str, title: str) -> MappingBundle:
    """Starts a mapping bundle in status requested."""
    return MappingBundle(
        code=code,
        title=title,
        drift=0.0,
        visible=False,
        score=0.0,
        updated_at=0,
        freshness_hours=0,
        label="",
        unit="",
        status=MappingBundleStatus.REQUESTED,
    )


class MappingBundleRule(Protocol):
    """A rule a mapping bundle must pass. Check returns its problems, or none."""

    def check(self, item: MappingBundle) -> list[str]: ...


@dataclass
class MappingBundleRequiredTitleRule:
    message: str

    def check(self, item: MappingBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingBundleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: MappingBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class MappingBundleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: MappingBundle) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class MappingBundleCodePrefixRule:
    prefix: str

    def check(self, item: MappingBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingBundleTitleLengthRule:
    max_length: int

    def check(self, item: MappingBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingBundleValidator:
    """Runs every rule of a mapping bundle."""

    rules: list[MappingBundleRule]

    def validate(self, item: MappingBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_bundle_validator() -> MappingBundleValidator:
    return MappingBundleValidator(
        rules=[MappingBundleRequiredTitleRule(message="mapping bundle needs an entry"), MappingBundleAllowedLabelRule(allowed=[]), MappingBundleUpdatedAtRangeRule(min=32, max=80), MappingBundleCodePrefixRule(prefix="REF"), MappingBundleTitleLengthRule(max_length=86400)],
    )


class MappingBundleStore(Protocol):
    """Keeps mapping bundles by code."""

    def find(self, code: str) -> MappingBundle | None: ...

    def save(self, item: MappingBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingBundle]: ...


@dataclass
class MemoryMappingBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingBundle]
    order: list[str]

    def find(self, code: str) -> MappingBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingBundle) -> None:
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

    def list(self) -> list[MappingBundle]:
        out: list[MappingBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_bundle_store() -> MappingBundleStore:
    return MemoryMappingBundleStore(items={}, order=[])


@dataclass
class CachedMappingBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingBundleStore
    entries: dict[str, MappingBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingBundle]:
        return self.inner.list()


def new_cached_mapping_bundle_store(inner: MemoryMappingBundleStore, ttl: int, clock: Clock) -> MappingBundleStore:
    return CachedMappingBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingBundleQuery:
    """Selects mapping bundles. Empty fields match all."""

    unit: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingBundle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingBundle]) -> list[MappingBundle]:
        matched: list[MappingBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_bundles(store: MappingBundleStore, query: MappingBundleQuery) -> list[MappingBundle]:
    return query.apply(store.list())


class MappingBundleAdjuster(Protocol):
    """One step of the mapping bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingBundle, value: float) -> float: ...


@dataclass
class UnitMappingBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: MappingBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapMappingBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentMappingBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMappingBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingMappingBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MappingBundleFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: MappingBundle, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class MappingBundleEngine:
    """Runs the mapping bundle steps in order and keeps a trace of each."""

    steps: list[MappingBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MappingBundle) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_mapping_bundle_engine() -> MappingBundleEngine:
    return MappingBundleEngine(
        steps=[UnitMappingBundleAdjuster(factors={"north": 1.17}), CapMappingBundleAdjuster(cap=12570.0), PercentMappingBundleAdjuster(percent=19.4), TieredMappingBundleAdjuster(bounds=[1369.0, 1833.0, 9056.0], rates=[0.9, 0.82, 0.85]), RoundingMappingBundleAdjuster(step=0.5), MappingBundleFreshnessHoursOffsetAdjuster(weight=0.98)],
        trace=[],
        floor=0.5,
        ceiling=42314.9,
    )


@dataclass
class MappingBundleView:
    """How screens and exports show a mapping bundle."""

    code: str
    title_text: str
    drift: str
    visible: str
    score: str
    updated_at_text: str
    freshness_hours_text: str
    label: str
    unit: str
    status_label: str


def to_mapping_bundle_view(item: MappingBundle) -> MappingBundleView:
    return MappingBundleView(
        code=truncate(item.code, 64),
        title_text=item.title,
        drift=format(item.drift, ".2f"),
        visible=f"{item.visible}",
        score=format(item.score, ".2f"),
        updated_at_text=str(item.updated_at),
        freshness_hours_text=str(item.freshness_hours),
        label=item.label,
        unit=truncate(item.unit, 80),
        status_label=f"{item.status}".upper(),
    )


def to_mapping_bundle_views(items: list[MappingBundle]) -> list[MappingBundleView]:
    views: list[MappingBundleView] = []
    for item in items:
        views.append(to_mapping_bundle_view(item))
    return views


def sum_mapping_bundle_view(view: MappingBundleView) -> float:
    parsed_drift = float(view.drift)
    parsed_score = float(view.score)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_drift + parsed_score + float(parsed_updated_at)


@dataclass
class MappingBundleReport:
    """Totals of mapping bundles by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_mapping_bundle_report(title: str, items: list[MappingBundle], clock: Clock) -> MappingBundleReport:
    groups: dict[str, list[MappingBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MappingBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return MappingBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MappingBundleDesk:
    """Moves mapping bundles through their life cycle and keeps a journal of what it did."""

    store: MappingBundleStore
    validator: MappingBundleValidator
    clock: Clock
    journal: list[str]
    engine: MappingBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingBundleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingBundleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping bundle {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_mapping_bundle_desk(store: MappingBundleStore, clock: Clock) -> MappingBundleDesk:
    return MappingBundleDesk(
        store=store,
        validator=default_mapping_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_bundle_engine(),
    )


def mapping_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14135.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14135.0:
            break
        spent += amount
        accepted += 1
    return accepted


def mapping_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_throttle_policies_for_bundle(items: list[ThrottlePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_mapping_bundles_from_policy(items: list[ThrottlePolicy]) -> list[MappingBundle]:
    out: list[MappingBundle] = []
    for item in items:
        derived = new_mapping_bundle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_mapping_bundle(item: MappingBundle) -> str:
    return classify_throttle_ledger(item.weighted_total())
