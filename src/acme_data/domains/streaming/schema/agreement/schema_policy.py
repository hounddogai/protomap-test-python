"""Schema policies: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SchemaPolicyStatus(StrEnum):
    """Where a schema policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SchemaPolicy:
    """A schema policy. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    floor_value: float
    version: int
    starts_at: int
    region: str
    owner_team: str
    null_ratio: float
    batch_size: int
    status: SchemaPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SchemaPolicyStatus) -> bool:
        match self.status:
            case SchemaPolicyStatus.PROPOSED:
                match next_:
                    case SchemaPolicyStatus.REJECTED:
                        return True
                return False
            case SchemaPolicyStatus.APPROVED:
                return next_ == SchemaPolicyStatus.REJECTED or next_ == SchemaPolicyStatus.WITHDRAWN
            case SchemaPolicyStatus.REJECTED:
                return next_ == SchemaPolicyStatus.WITHDRAWN
        return False

    def move_to(self, next_: SchemaPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'schema policy'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.floor_value - self.null_ratio, 2)

    def copy(self) -> SchemaPolicy:
        return SchemaPolicy(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            floor_value=self.floor_value,
            version=self.version,
            starts_at=self.starts_at,
            region=self.region,
            owner_team=self.owner_team,
            null_ratio=self.null_ratio,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_schema_policy(code: str, title: str) -> SchemaPolicy:
    """Starts a schema policy in status proposed."""
    return SchemaPolicy(
        code=code,
        title=title,
        quantity=0,
        floor_value=0.0,
        version=0,
        starts_at=0,
        region="",
        owner_team="",
        null_ratio=0.0,
        batch_size=0,
        status=SchemaPolicyStatus.PROPOSED,
    )


class SchemaPolicyRule(Protocol):
    """A rule a schema policy must pass. Check returns its problems, or none."""

    def check(self, item: SchemaPolicy) -> list[str]: ...


@dataclass
class SchemaPolicyTitleLengthRule:
    max_length: int

    def check(self, item: SchemaPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaPolicyOwnerTeamLengthRule:
    max_length: int

    def check(self, item: SchemaPolicy) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaPolicyCodePrefixRule:
    prefix: str

    def check(self, item: SchemaPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaPolicyValidator:
    """Runs every rule of a schema policy."""

    rules: list[SchemaPolicyRule]

    def validate(self, item: SchemaPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_policy_validator() -> SchemaPolicyValidator:
    return SchemaPolicyValidator(
        rules=[SchemaPolicyTitleLengthRule(max_length=255), SchemaPolicyOwnerTeamLengthRule(max_length=80), SchemaPolicyCodePrefixRule(prefix="ACM")],
    )


class SchemaPolicyStore(Protocol):
    """Keeps schema policies by code."""

    def find(self, code: str) -> SchemaPolicy | None: ...

    def save(self, item: SchemaPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaPolicy]: ...


@dataclass
class MemorySchemaPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaPolicy]
    order: list[str]

    def find(self, code: str) -> SchemaPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaPolicy) -> None:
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

    def list(self) -> list[SchemaPolicy]:
        out: list[SchemaPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_policy_store() -> SchemaPolicyStore:
    return MemorySchemaPolicyStore(items={}, order=[])


@dataclass
class CachedSchemaPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaPolicyStore
    entries: dict[str, SchemaPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaPolicy]:
        return self.inner.list()


def new_cached_schema_policy_store(inner: MemorySchemaPolicyStore, ttl: int, clock: Clock) -> SchemaPolicyStore:
    return CachedSchemaPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaPolicyQuery:
    """Selects schema policies. Empty fields match all."""

    region: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaPolicy) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaPolicy]) -> list[SchemaPolicy]:
        matched: list[SchemaPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_policies(store: SchemaPolicyStore, query: SchemaPolicyQuery) -> list[SchemaPolicy]:
    return query.apply(store.list())


class SchemaPolicyFactor(Protocol):
    """One step of the schema policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaPolicy, value: float) -> float: ...


@dataclass
class FlaggedSchemaPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSchemaPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionSchemaPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SchemaPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSchemaPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSchemaPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSchemaPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchemaPolicyEngine:
    """Runs the schema policy steps in order and keeps a trace of each."""

    steps: list[SchemaPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SchemaPolicy) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schema_policy_engine(flags: Registry) -> SchemaPolicyEngine:
    return SchemaPolicyEngine(
        steps=[FlaggedSchemaPolicyAdjuster(flags=flags, flag="schema-policy-strict", percent=-8.8), RoundingSchemaPolicyAdjuster(step=0.25), RegionSchemaPolicyAdjuster(factors={"west": 0.97}), TieredSchemaPolicyAdjuster(bounds=[623.0, 1677.0, 9951.0], rates=[1.12, 0.81, 0.82]), CapSchemaPolicyAdjuster(cap=42317.0), PercentSchemaPolicyAdjuster(percent=-14.7)],
        trace=[],
        floor=3.0,
        ceiling=87966.3,
    )


@dataclass
class SchemaPolicyView:
    """How screens and exports show a schema policy."""

    code: str
    title: str
    quantity_text: str
    floor_value_text: str
    version_text: str
    starts_at: str
    region_text: str
    owner_team: str
    null_ratio: str
    batch_size: str
    status_label: str


def to_schema_policy_view(item: SchemaPolicy) -> SchemaPolicyView:
    return SchemaPolicyView(
        code=truncate(item.code, 40),
        title=item.title,
        quantity_text=str(item.quantity),
        floor_value_text=format(item.floor_value, ".2f"),
        version_text=str(item.version),
        starts_at=str(item.starts_at),
        region_text=truncate(item.region, 80),
        owner_team=item.owner_team,
        null_ratio=format(item.null_ratio, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_schema_policy_views(items: list[SchemaPolicy]) -> list[SchemaPolicyView]:
    views: list[SchemaPolicyView] = []
    for item in items:
        views.append(to_schema_policy_view(item))
    return views


def sum_schema_policy_view(view: SchemaPolicyView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_floor_value = float(view.floor_value_text)
    parsed_version = int(view.version_text)
    return float(parsed_quantity) + parsed_floor_value + float(parsed_version)


@dataclass
class SchemaPolicyReport:
    """Totals of schema policies by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_schema_policy_report(title: str, items: list[SchemaPolicy], clock: Clock) -> SchemaPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return SchemaPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaPolicyCoordinator:
    """Moves schema policies through their life cycle and keeps a journal of what it did."""

    store: SchemaPolicyStore
    validator: SchemaPolicyValidator
    clock: Clock
    journal: list[str]
    engine: SchemaPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaPolicyStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaPolicyStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema policy {code} not found")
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


def new_schema_policy_coordinator(
    store: SchemaPolicyStore,
    clock: Clock,
    flags: Registry,
) -> SchemaPolicyCoordinator:
    return SchemaPolicyCoordinator(
        store=store,
        validator=default_schema_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_policy_engine(flags),
    )


def schema_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_schema_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_schema_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_schema_policy_code(code: str) -> str:
    """Puts a schema policy code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"
