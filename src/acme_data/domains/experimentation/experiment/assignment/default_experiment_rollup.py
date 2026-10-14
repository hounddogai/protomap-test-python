"""Default experiment rollups: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.window.exposure_manifest import ExposureManifest
from acme_data.domains.experimentation.exposure.window.exposure_window import exposure_window_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DefaultExperimentRollupStatus(StrEnum):
    """Where a default experiment rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultExperimentRollup:
    """A default experiment rollup. Its code is unique within a tenant."""

    code: str
    title: str
    sequence: int
    ends_at: int
    rate: float
    status: DefaultExperimentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExperimentRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultExperimentRollupStatus) -> bool:
        match self.status:
            case DefaultExperimentRollupStatus.REQUESTED:
                return next_ == DefaultExperimentRollupStatus.REVOKED
            case DefaultExperimentRollupStatus.GRANTED:
                return next_ == DefaultExperimentRollupStatus.EXPIRED
            case DefaultExperimentRollupStatus.REVOKED:
                return next_ == DefaultExperimentRollupStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultExperimentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default experiment rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'default experiment rollup'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.sequence) * self.rate, 2)

    def copy(self) -> DefaultExperimentRollup:
        return DefaultExperimentRollup(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            ends_at=self.ends_at,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_experiment_rollup(code: str, title: str) -> DefaultExperimentRollup:
    """Starts a default experiment rollup in status requested."""
    return DefaultExperimentRollup(
        code=code,
        title=title,
        sequence=0,
        ends_at=0,
        rate=0.0,
        status=DefaultExperimentRollupStatus.REQUESTED,
    )


class DefaultExperimentRollupRule(Protocol):
    """A rule a default experiment rollup must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExperimentRollup) -> list[str]: ...


@dataclass
class DefaultExperimentRollupEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultExperimentRollup) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultExperimentRollupCodePrefixRule:
    prefix: str

    def check(self, item: DefaultExperimentRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultExperimentRollupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultExperimentRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class DefaultExperimentRollupRateRangeRule:
    min: float
    max: float

    def check(self, item: DefaultExperimentRollup) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class DefaultExperimentRollupSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DefaultExperimentRollup) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultExperimentRollupRequiredTitleRule:
    message: str

    def check(self, item: DefaultExperimentRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExperimentRollupValidator:
    """Runs every rule of a default experiment rollup."""

    rules: list[DefaultExperimentRollupRule]

    def validate(self, item: DefaultExperimentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultExperimentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExperimentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_experiment_rollup_validator() -> DefaultExperimentRollupValidator:
    return DefaultExperimentRollupValidator(
        rules=[DefaultExperimentRollupEndsAtRangeRule(min=32, max=80), DefaultExperimentRollupCodePrefixRule(prefix="ACM"), DefaultExperimentRollupAllowedCodeRule(allowed=["global"]), DefaultExperimentRollupRateRangeRule(min=7.3, max=2839.9), DefaultExperimentRollupSequenceRangeRule(min=16, max=32), DefaultExperimentRollupRequiredTitleRule(message="default experiment rollup needs this field")],
    )


class DefaultExperimentRollupStore(Protocol):
    """Keeps default experiment rollups by code."""

    def find(self, code: str) -> DefaultExperimentRollup | None: ...

    def save(self, item: DefaultExperimentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultExperimentRollup]: ...


@dataclass
class MemoryDefaultExperimentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultExperimentRollup]
    order: list[str]

    def find(self, code: str) -> DefaultExperimentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultExperimentRollup) -> None:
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

    def list(self) -> list[DefaultExperimentRollup]:
        out: list[DefaultExperimentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_experiment_rollup_store() -> DefaultExperimentRollupStore:
    return MemoryDefaultExperimentRollupStore(items={}, order=[])


@dataclass
class CachedDefaultExperimentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultExperimentRollupStore
    entries: dict[str, DefaultExperimentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultExperimentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultExperimentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultExperimentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultExperimentRollup]:
        return self.inner.list()


def new_cached_default_experiment_rollup_store(
    inner: MemoryDefaultExperimentRollupStore,
    ttl: int,
    clock: Clock,
) -> DefaultExperimentRollupStore:
    return CachedDefaultExperimentRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultExperimentRollupQuery:
    """Selects default experiment rollups. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultExperimentRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultExperimentRollup]) -> list[DefaultExperimentRollup]:
        matched: list[DefaultExperimentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_experiment_rollups(
    store: DefaultExperimentRollupStore,
    query: DefaultExperimentRollupQuery,
) -> list[DefaultExperimentRollup]:
    return query.apply(store.list())


class DefaultExperimentRollupAdjuster(Protocol):
    """One step of the default experiment rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultExperimentRollup, value: float) -> float: ...


@dataclass
class TieredDefaultExperimentRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultExperimentRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDefaultExperimentRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultExperimentRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultExperimentRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultExperimentRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultExperimentRollupSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: DefaultExperimentRollup, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class TitleDefaultExperimentRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultExperimentRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultExperimentRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultExperimentRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultExperimentRollupEngine:
    """Runs the default experiment rollup steps in order and keeps a trace of each."""

    steps: list[DefaultExperimentRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultExperimentRollup) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultExperimentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_experiment_rollup_engine(flags: Registry) -> DefaultExperimentRollupEngine:
    return DefaultExperimentRollupEngine(
        steps=[TieredDefaultExperimentRollupAdjuster(bounds=[4015.0, 4295.0, 6591.0, 7506.0], rates=[0.94, 0.98, 0.91, 1.17]), FlaggedDefaultExperimentRollupAdjuster(flags=flags, flag="default-experiment-rollup-primary", percent=-7.9), CapDefaultExperimentRollupAdjuster(cap=35510.0), DefaultExperimentRollupSequenceOffsetAdjuster(weight=1.85), TitleDefaultExperimentRollupAdjuster(factors={"retail": 0.97, "online": 0.93, "south": 1.15}), PercentDefaultExperimentRollupAdjuster(percent=-13.5)],
        trace=[],
        floor=1.2,
        ceiling=53450.4,
    )


@dataclass
class DefaultExperimentRollupView:
    """How screens and exports show a default experiment rollup."""

    code: str
    title: str
    sequence: str
    ends_at_text: str
    rate: str
    status_label: str


def to_default_experiment_rollup_view(item: DefaultExperimentRollup) -> DefaultExperimentRollupView:
    return DefaultExperimentRollupView(
        code=item.code,
        title=truncate(item.title, 64),
        sequence=str(item.sequence),
        ends_at_text=str(item.ends_at),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_experiment_rollup_views(items: list[DefaultExperimentRollup]) -> list[DefaultExperimentRollupView]:
    views: list[DefaultExperimentRollupView] = []
    for item in items:
        views.append(to_default_experiment_rollup_view(item))
    return views


def sum_default_experiment_rollup_view(view: DefaultExperimentRollupView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_ends_at = int(view.ends_at_text)
    parsed_rate = float(view.rate)
    return float(parsed_sequence) + float(parsed_ends_at) + parsed_rate


@dataclass
class DefaultExperimentRollupDesk:
    """Moves default experiment rollups through their life cycle and keeps a journal of what it did."""

    store: DefaultExperimentRollupStore
    validator: DefaultExperimentRollupValidator
    clock: Clock
    journal: list[str]
    engine: DefaultExperimentRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default experiment rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultExperimentRollupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default experiment rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultExperimentRollupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default experiment rollup {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_experiment_rollup_desk(
    store: DefaultExperimentRollupStore,
    clock: Clock,
    flags: Registry,
) -> DefaultExperimentRollupDesk:
    return DefaultExperimentRollupDesk(
        store=store,
        validator=default_default_experiment_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_default_experiment_rollup_engine(flags),
    )


def default_experiment_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85173.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85173.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_experiment_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_exposure_manifests_for_rollup(items: list[ExposureManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_default_experiment_rollups_from_manifest(items: list[ExposureManifest]) -> list[DefaultExperimentRollup]:
    out: list[DefaultExperimentRollup] = []
    for item in items:
        derived = new_default_experiment_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_default_experiment_rollup(item: DefaultExperimentRollup) -> float:
    return exposure_window_weight(9, True)
