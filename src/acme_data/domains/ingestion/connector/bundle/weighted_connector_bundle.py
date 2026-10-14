"""Weighted connector bundles: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.entry.sync_run_entry import SyncRunEntry, classify_sync_run_entry
from acme_data.domains.ingestion.throttle.ledger.primary_throttle_ledger import (
    PrimaryThrottleLedger,
    classify_primary_throttle_ledger,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedConnectorBundleStatus(StrEnum):
    """Where a weighted connector bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedConnectorBundle:
    """A weighted connector bundle. Its code is unique within a tenant."""

    code: str
    name: str
    pinned: bool
    watermark: int
    owner_team: str
    starts_at: int
    weight: float
    owner_id: str
    visible: bool
    column: str
    retries: int
    status: WeightedConnectorBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConnectorBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedConnectorBundleStatus) -> bool:
        match self.status:
            case WeightedConnectorBundleStatus.CREATED:
                match next_:
                    case WeightedConnectorBundleStatus.VALIDATED | WeightedConnectorBundleStatus.RETIRED:
                        return True
                return False
            case WeightedConnectorBundleStatus.VALIDATED:
                return next_ == WeightedConnectorBundleStatus.PUBLISHED or next_ == WeightedConnectorBundleStatus.RETIRED
            case WeightedConnectorBundleStatus.PUBLISHED:
                return next_ == WeightedConnectorBundleStatus.RETIRED
        return False

    def move_to(self, next_: WeightedConnectorBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted connector bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted connector bundle'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.starts_at) - float(self.retries), 2)

    def copy(self) -> WeightedConnectorBundle:
        return WeightedConnectorBundle(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            watermark=self.watermark,
            owner_team=self.owner_team,
            starts_at=self.starts_at,
            weight=self.weight,
            owner_id=self.owner_id,
            visible=self.visible,
            column=self.column,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_connector_bundle(code: str, name: str) -> WeightedConnectorBundle:
    """Starts a weighted connector bundle in status created."""
    return WeightedConnectorBundle(
        code=code,
        name=name,
        pinned=False,
        watermark=0,
        owner_team="",
        starts_at=0,
        weight=0.0,
        owner_id="",
        visible=False,
        column="",
        retries=0,
        status=WeightedConnectorBundleStatus.CREATED,
    )


class WeightedConnectorBundleRule(Protocol):
    """A rule a weighted connector bundle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConnectorBundle) -> list[str]: ...


@dataclass
class WeightedConnectorBundleRequiredCodeRule:
    message: str

    def check(self, item: WeightedConnectorBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConnectorBundleRequiredOwnerTeamRule:
    message: str

    def check(self, item: WeightedConnectorBundle) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConnectorBundleNameLengthRule:
    max_length: int

    def check(self, item: WeightedConnectorBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConnectorBundleRetriesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConnectorBundle) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedConnectorBundleCodePrefixRule:
    prefix: str

    def check(self, item: WeightedConnectorBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedConnectorBundleCodeLengthRule:
    max_length: int

    def check(self, item: WeightedConnectorBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConnectorBundleValidator:
    """Runs every rule of a weighted connector bundle."""

    rules: list[WeightedConnectorBundleRule]

    def validate(self, item: WeightedConnectorBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedConnectorBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConnectorBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_connector_bundle_validator() -> WeightedConnectorBundleValidator:
    return WeightedConnectorBundleValidator(
        rules=[WeightedConnectorBundleRequiredCodeRule(message="weighted connector bundle needs a value"), WeightedConnectorBundleRequiredOwnerTeamRule(message="weighted connector bundle needs a value"), WeightedConnectorBundleNameLengthRule(max_length=16), WeightedConnectorBundleRetriesRangeRule(min=80, max=86400), WeightedConnectorBundleCodePrefixRule(prefix="X"), WeightedConnectorBundleCodeLengthRule(max_length=32)],
    )


class WeightedConnectorBundleStore(Protocol):
    """Keeps weighted connector bundles by code."""

    def find(self, code: str) -> WeightedConnectorBundle | None: ...

    def save(self, item: WeightedConnectorBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedConnectorBundle]: ...


@dataclass
class MemoryWeightedConnectorBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedConnectorBundle]
    order: list[str]

    def find(self, code: str) -> WeightedConnectorBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedConnectorBundle) -> None:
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

    def list(self) -> list[WeightedConnectorBundle]:
        out: list[WeightedConnectorBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_connector_bundle_store() -> WeightedConnectorBundleStore:
    return MemoryWeightedConnectorBundleStore(items={}, order=[])


@dataclass
class CachedWeightedConnectorBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedConnectorBundleStore
    entries: dict[str, WeightedConnectorBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedConnectorBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedConnectorBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedConnectorBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedConnectorBundle]:
        return self.inner.list()


def new_cached_weighted_connector_bundle_store(
    inner: MemoryWeightedConnectorBundleStore,
    ttl: int,
    clock: Clock,
) -> WeightedConnectorBundleStore:
    return CachedWeightedConnectorBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedConnectorBundleQuery:
    """Selects weighted connector bundles. Empty fields match all."""

    owner_team: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedConnectorBundle) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedConnectorBundle]) -> list[WeightedConnectorBundle]:
        matched: list[WeightedConnectorBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_connector_bundles(
    store: WeightedConnectorBundleStore,
    query: WeightedConnectorBundleQuery,
) -> list[WeightedConnectorBundle]:
    return query.apply(store.list())


class WeightedConnectorBundleAdjuster(Protocol):
    """One step of the weighted connector bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConnectorBundle, value: float) -> float: ...


@dataclass
class FlaggedWeightedConnectorBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedConnectorBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamWeightedConnectorBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: WeightedConnectorBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedConnectorBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedConnectorBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumWeightedConnectorBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedConnectorBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapWeightedConnectorBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedConnectorBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedConnectorBundleWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: WeightedConnectorBundle, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class WeightedConnectorBundleEngine:
    """Runs the weighted connector bundle steps in order and keeps a trace of each."""

    steps: list[WeightedConnectorBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedConnectorBundle) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[WeightedConnectorBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_connector_bundle_engine(flags: Registry) -> WeightedConnectorBundleEngine:
    return WeightedConnectorBundleEngine(
        steps=[FlaggedWeightedConnectorBundleAdjuster(flags=flags, flag="weighted-connector-bundle-rolling", percent=-9.7), OwnerTeamWeightedConnectorBundleAdjuster(factors={"central": 0.88, "south": 0.82, "retail": 0.71}), RoundingWeightedConnectorBundleAdjuster(step=5.0), MinimumWeightedConnectorBundleAdjuster(minimum=45.0), CapWeightedConnectorBundleAdjuster(cap=28181.0), WeightedConnectorBundleWeightOffsetAdjuster(weight=1.2)],
        trace=[],
        floor=3.9,
        ceiling=72544.7,
    )


@dataclass
class WeightedConnectorBundleView:
    """How screens and exports show a weighted connector bundle."""

    code: str
    name_text: str
    pinned: str
    watermark: str
    owner_team_text: str
    starts_at: str
    weight: str
    owner_id: str
    visible: str
    column_text: str
    retries: str
    status_label: str


def to_weighted_connector_bundle_view(item: WeightedConnectorBundle) -> WeightedConnectorBundleView:
    return WeightedConnectorBundleView(
        code=truncate(item.code, 40),
        name_text=truncate(item.name, 64),
        pinned=f"{item.pinned}",
        watermark=str(item.watermark),
        owner_team_text=item.owner_team,
        starts_at=str(item.starts_at),
        weight=format(item.weight, ".2f"),
        owner_id=item.owner_id,
        visible=f"{item.visible}",
        column_text=item.column,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_connector_bundle_views(items: list[WeightedConnectorBundle]) -> list[WeightedConnectorBundleView]:
    views: list[WeightedConnectorBundleView] = []
    for item in items:
        views.append(to_weighted_connector_bundle_view(item))
    return views


def sum_weighted_connector_bundle_view(view: WeightedConnectorBundleView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_starts_at = int(view.starts_at)
    parsed_weight = float(view.weight)
    return float(parsed_watermark) + float(parsed_starts_at) + parsed_weight


@dataclass
class WeightedConnectorBundleDesk:
    """Moves weighted connector bundles through their life cycle and keeps a journal of what it did."""

    store: WeightedConnectorBundleStore
    validator: WeightedConnectorBundleValidator
    clock: Clock
    journal: list[str]
    engine: WeightedConnectorBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted connector bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedConnectorBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted connector bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedConnectorBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted connector bundle {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_connector_bundle_desk(
    store: WeightedConnectorBundleStore,
    clock: Clock,
    flags: Registry,
) -> WeightedConnectorBundleDesk:
    return WeightedConnectorBundleDesk(
        store=store,
        validator=default_weighted_connector_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_connector_bundle_engine(flags),
    )


def merge_weighted_connector_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_weighted_connector_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-connector-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_throttle_ledgers_for_bundle(items: list[PrimaryThrottleLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_weighted_connector_bundles_from_ledger(
    items: list[PrimaryThrottleLedger],
) -> list[WeightedConnectorBundle]:
    out: list[WeightedConnectorBundle] = []
    for item in items:
        derived = new_weighted_connector_bundle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_weighted_connector_bundle(item: WeightedConnectorBundle) -> str:
    return classify_primary_throttle_ledger(item.net_volume())


def summarize_sync_run_entries_for_bundle(items: list[SyncRunEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_connector_bundles_from_entry(items: list[SyncRunEntry]) -> list[WeightedConnectorBundle]:
    out: list[WeightedConnectorBundle] = []
    for item in items:
        derived = new_weighted_connector_bundle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_weighted_connector_bundle(item: WeightedConnectorBundle) -> str:
    return classify_sync_run_entry(item.net_volume())
