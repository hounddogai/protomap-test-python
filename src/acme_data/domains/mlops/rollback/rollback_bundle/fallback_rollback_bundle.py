"""Fallback rollback bundles: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.plan.rollback_group import RollbackGroup
from acme_data.domains.mlops.rollback.plan.rollback_plan import classify_rollback_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackRollbackBundleStatus(StrEnum):
    """Where a fallback rollback bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackRollbackBundle:
    """One fallback rollback bundle, with what the planners need to act on it."""

    code: str
    name: str
    label: str
    weight: float
    schema_version: int
    status: FallbackRollbackBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRollbackBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackRollbackBundleStatus) -> bool:
        match self.status:
            case FallbackRollbackBundleStatus.REQUESTED:
                return next_ == FallbackRollbackBundleStatus.GRANTED
            case FallbackRollbackBundleStatus.GRANTED:
                match next_:
                    case FallbackRollbackBundleStatus.REVOKED:
                        return True
                return False
            case FallbackRollbackBundleStatus.REVOKED:
                match next_:
                    case FallbackRollbackBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackRollbackBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rollback bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'fallback rollback bundle'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.schema_version) * self.weight, 2)

    def copy(self) -> FallbackRollbackBundle:
        return FallbackRollbackBundle(
            code=self.code,
            name=self.name,
            label=self.label,
            weight=self.weight,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_rollback_bundle(code: str, name: str) -> FallbackRollbackBundle:
    """Starts a fallback rollback bundle in status requested."""
    return FallbackRollbackBundle(
        code=code,
        name=name,
        label="",
        weight=0.0,
        schema_version=0,
        status=FallbackRollbackBundleStatus.REQUESTED,
    )


class FallbackRollbackBundleRule(Protocol):
    """A rule a fallback rollback bundle must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRollbackBundle) -> list[str]: ...


@dataclass
class FallbackRollbackBundleCodePrefixRule:
    prefix: str

    def check(self, item: FallbackRollbackBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackRollbackBundleRequiredNameRule:
    message: str

    def check(self, item: FallbackRollbackBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRollbackBundleSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRollbackBundle) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class FallbackRollbackBundleWeightRangeRule:
    min: float
    max: float

    def check(self, item: FallbackRollbackBundle) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class FallbackRollbackBundleValidator:
    """Runs every rule of a fallback rollback bundle."""

    rules: list[FallbackRollbackBundleRule]

    def validate(self, item: FallbackRollbackBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackRollbackBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRollbackBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rollback_bundle_validator() -> FallbackRollbackBundleValidator:
    return FallbackRollbackBundleValidator(
        rules=[FallbackRollbackBundleCodePrefixRule(prefix="REF"), FallbackRollbackBundleRequiredNameRule(message="fallback rollback bundle needs an entry"), FallbackRollbackBundleSchemaVersionRangeRule(min=32, max=64), FallbackRollbackBundleWeightRangeRule(min=8.6, max=3066.5)],
    )


class FallbackRollbackBundleStore(Protocol):
    """Keeps fallback rollback bundles by code."""

    def find(self, code: str) -> FallbackRollbackBundle | None: ...

    def save(self, item: FallbackRollbackBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackRollbackBundle]: ...


@dataclass
class MemoryFallbackRollbackBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackRollbackBundle]
    order: list[str]

    def find(self, code: str) -> FallbackRollbackBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackRollbackBundle) -> None:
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

    def list(self) -> list[FallbackRollbackBundle]:
        out: list[FallbackRollbackBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_rollback_bundle_store() -> FallbackRollbackBundleStore:
    return MemoryFallbackRollbackBundleStore(items={}, order=[])


@dataclass
class CachedFallbackRollbackBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackRollbackBundleStore
    entries: dict[str, FallbackRollbackBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackRollbackBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackRollbackBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackRollbackBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackRollbackBundle]:
        return self.inner.list()


def new_cached_fallback_rollback_bundle_store(
    inner: MemoryFallbackRollbackBundleStore,
    ttl: int,
    clock: Clock,
) -> FallbackRollbackBundleStore:
    return CachedFallbackRollbackBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackRollbackBundleQuery:
    """Selects fallback rollback bundles. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackRollbackBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackRollbackBundle]) -> list[FallbackRollbackBundle]:
        matched: list[FallbackRollbackBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_rollback_bundles(
    store: FallbackRollbackBundleStore,
    query: FallbackRollbackBundleQuery,
) -> list[FallbackRollbackBundle]:
    return query.apply(store.list())


class FallbackRollbackBundleFactor(Protocol):
    """One step of the fallback rollback bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRollbackBundle, value: float) -> float: ...


@dataclass
class NameFallbackRollbackBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackRollbackBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackRollbackBundleWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: FallbackRollbackBundle, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class RoundingFallbackRollbackBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackRollbackBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFallbackRollbackBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackRollbackBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackRollbackBundleEngine:
    """Runs the fallback rollback bundle steps in order and keeps a trace of each."""

    steps: list[FallbackRollbackBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackRollbackBundle) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackRollbackBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_rollback_bundle_engine(flags: Registry) -> FallbackRollbackBundleEngine:
    return FallbackRollbackBundleEngine(
        steps=[NameFallbackRollbackBundleAdjuster(factors={"north": 0.8, "west": 0.92, "east": 1.07}), FallbackRollbackBundleWeightOffsetAdjuster(weight=0.26), RoundingFallbackRollbackBundleAdjuster(step=0.25), FlaggedFallbackRollbackBundleAdjuster(flags=flags, flag="fallback-rollback-bundle-global", percent=3.8)],
        trace=[],
        floor=3.0,
        ceiling=41805.3,
    )


@dataclass
class FallbackRollbackBundleView:
    """How screens and exports show a fallback rollback bundle."""

    code: str
    name_text: str
    label: str
    weight_text: str
    schema_version_text: str
    status_label: str


def to_fallback_rollback_bundle_view(item: FallbackRollbackBundle) -> FallbackRollbackBundleView:
    return FallbackRollbackBundleView(
        code=truncate(item.code, 80),
        name_text=item.name,
        label=item.label,
        weight_text=format(item.weight, ".2f"),
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_rollback_bundle_views(items: list[FallbackRollbackBundle]) -> list[FallbackRollbackBundleView]:
    views: list[FallbackRollbackBundleView] = []
    for item in items:
        views.append(to_fallback_rollback_bundle_view(item))
    return views


def sum_fallback_rollback_bundle_view(view: FallbackRollbackBundleView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_weight + float(parsed_schema_version)


@dataclass
class FallbackRollbackBundleWorkflow:
    """Moves fallback rollback bundles through their life cycle and keeps a journal of what it did."""

    store: FallbackRollbackBundleStore
    validator: FallbackRollbackBundleValidator
    clock: Clock
    journal: list[str]
    engine: FallbackRollbackBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rollback bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackRollbackBundleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rollback bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackRollbackBundleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rollback bundle {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_fallback_rollback_bundle_workflow(
    store: FallbackRollbackBundleStore,
    clock: Clock,
    flags: Registry,
) -> FallbackRollbackBundleWorkflow:
    return FallbackRollbackBundleWorkflow(
        store=store,
        validator=default_fallback_rollback_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_rollback_bundle_engine(flags),
    )


def probe_fallback_rollback_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-rollback-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_fallback_rollback_bundle_code(code: str) -> str:
    """Puts a fallback rollback bundle code in its canonical FRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FRB-"):
        return clean
    return f"FRB-{clean.replace(' ', '-')}"


def fallback_rollback_bundle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_rollback_groups_for_bundle(items: list[RollbackGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_fallback_rollback_bundles_from_group(items: list[RollbackGroup]) -> list[FallbackRollbackBundle]:
    out: list[FallbackRollbackBundle] = []
    for item in items:
        derived = new_fallback_rollback_bundle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_fallback_rollback_bundle(item: FallbackRollbackBundle) -> str:
    return classify_rollback_plan(item.net_load())
