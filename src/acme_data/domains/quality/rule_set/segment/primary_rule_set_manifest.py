"""Primary rule set manifests: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryRuleSetManifestStatus(StrEnum):
    """Where a primary rule set manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryRuleSetManifest:
    """A primary rule set manifest. Its code is unique within a tenant."""

    code: str
    name: str
    archived: bool
    tags: list[str]
    attributes: dict[str, str]
    score: float
    status: PrimaryRuleSetManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRuleSetManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRuleSetManifestStatus) -> bool:
        match self.status:
            case PrimaryRuleSetManifestStatus.DRAFT:
                return next_ == PrimaryRuleSetManifestStatus.ACTIVE
            case PrimaryRuleSetManifestStatus.PENDING:
                match next_:
                    case PrimaryRuleSetManifestStatus.ACTIVE | PrimaryRuleSetManifestStatus.CLOSED:
                        return True
                return False
            case PrimaryRuleSetManifestStatus.ACTIVE:
                match next_:
                    case PrimaryRuleSetManifestStatus.SUSPENDED | PrimaryRuleSetManifestStatus.CLOSED:
                        return True
                return False
            case PrimaryRuleSetManifestStatus.SUSPENDED:
                match next_:
                    case PrimaryRuleSetManifestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryRuleSetManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary rule set manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PrimaryRuleSetManifest:
        return PrimaryRuleSetManifest(
            code=self.code,
            name=self.name,
            archived=self.archived,
            tags=self.tags,
            attributes=self.attributes,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_rule_set_manifest(code: str, name: str) -> PrimaryRuleSetManifest:
    """Starts a primary rule set manifest in status draft."""
    return PrimaryRuleSetManifest(
        code=code,
        name=name,
        archived=False,
        tags=[],
        attributes={},
        score=0.0,
        status=PrimaryRuleSetManifestStatus.DRAFT,
    )


class PrimaryRuleSetManifestRule(Protocol):
    """A rule a primary rule set manifest must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRuleSetManifest) -> list[str]: ...


@dataclass
class PrimaryRuleSetManifestRequiredCodeRule:
    message: str

    def check(self, item: PrimaryRuleSetManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRuleSetManifestRequiredNameRule:
    message: str

    def check(self, item: PrimaryRuleSetManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRuleSetManifestAllowedNameRule:
    allowed: list[str]

    def check(self, item: PrimaryRuleSetManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class PrimaryRuleSetManifestValidator:
    """Runs every rule of a primary rule set manifest."""

    rules: list[PrimaryRuleSetManifestRule]

    def validate(self, item: PrimaryRuleSetManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryRuleSetManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRuleSetManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_rule_set_manifest_validator() -> PrimaryRuleSetManifestValidator:
    return PrimaryRuleSetManifestValidator(
        rules=[PrimaryRuleSetManifestRequiredCodeRule(message="primary rule set manifest needs this field"), PrimaryRuleSetManifestRequiredNameRule(message="primary rule set manifest needs an entry"), PrimaryRuleSetManifestAllowedNameRule(allowed=["strict"])],
    )


class PrimaryRuleSetManifestStore(Protocol):
    """Keeps primary rule set manifests by code."""

    def find(self, code: str) -> PrimaryRuleSetManifest | None: ...

    def save(self, item: PrimaryRuleSetManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRuleSetManifest]: ...


@dataclass
class MemoryPrimaryRuleSetManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRuleSetManifest]
    order: list[str]

    def find(self, code: str) -> PrimaryRuleSetManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRuleSetManifest) -> None:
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

    def list(self) -> list[PrimaryRuleSetManifest]:
        out: list[PrimaryRuleSetManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_rule_set_manifest_store() -> PrimaryRuleSetManifestStore:
    return MemoryPrimaryRuleSetManifestStore(items={}, order=[])


@dataclass
class CachedPrimaryRuleSetManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRuleSetManifestStore
    entries: dict[str, PrimaryRuleSetManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRuleSetManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRuleSetManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRuleSetManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRuleSetManifest]:
        return self.inner.list()


def new_cached_primary_rule_set_manifest_store(
    inner: MemoryPrimaryRuleSetManifestStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRuleSetManifestStore:
    return CachedPrimaryRuleSetManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRuleSetManifestQuery:
    """Selects primary rule set manifests. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRuleSetManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRuleSetManifest]) -> list[PrimaryRuleSetManifest]:
        matched: list[PrimaryRuleSetManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_rule_set_manifests(
    store: PrimaryRuleSetManifestStore,
    query: PrimaryRuleSetManifestQuery,
) -> list[PrimaryRuleSetManifest]:
    return query.apply(store.list())


class PrimaryRuleSetManifestAdjuster(Protocol):
    """One step of the primary rule set manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryRuleSetManifest, value: float) -> float: ...


@dataclass
class PercentPrimaryRuleSetManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryRuleSetManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryRuleSetManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryRuleSetManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryRuleSetManifestScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PrimaryRuleSetManifest, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedPrimaryRuleSetManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryRuleSetManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryRuleSetManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryRuleSetManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryRuleSetManifestEngine:
    """Runs the primary rule set manifest steps in order and keeps a trace of each."""

    steps: list[PrimaryRuleSetManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryRuleSetManifest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryRuleSetManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_rule_set_manifest_engine(flags: Registry) -> PrimaryRuleSetManifestEngine:
    return PrimaryRuleSetManifestEngine(
        steps=[PercentPrimaryRuleSetManifestAdjuster(percent=-4.4), TieredPrimaryRuleSetManifestAdjuster(bounds=[449.0, 5788.0, 8331.0], rates=[1.08, 0.84, 1.03]), PrimaryRuleSetManifestScoreOffsetAdjuster(weight=0.29), FlaggedPrimaryRuleSetManifestAdjuster(flags=flags, flag="primary-rule-set-manifest-regional", percent=8.3), RoundingPrimaryRuleSetManifestAdjuster(step=0.5)],
        trace=[],
        floor=4.9,
        ceiling=77328.1,
    )


@dataclass
class PrimaryRuleSetManifestView:
    """How screens and exports show a primary rule set manifest."""

    code: str
    name: str
    archived: str
    score: str
    status_label: str


def to_primary_rule_set_manifest_view(item: PrimaryRuleSetManifest) -> PrimaryRuleSetManifestView:
    return PrimaryRuleSetManifestView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 40),
        archived=f"{item.archived}",
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_rule_set_manifest_views(items: list[PrimaryRuleSetManifest]) -> list[PrimaryRuleSetManifestView]:
    views: list[PrimaryRuleSetManifestView] = []
    for item in items:
        views.append(to_primary_rule_set_manifest_view(item))
    return views


def sum_primary_rule_set_manifest_view(view: PrimaryRuleSetManifestView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class PrimaryRuleSetManifestManager:
    """Moves primary rule set manifests through their life cycle and keeps a journal of what it did."""

    store: PrimaryRuleSetManifestStore
    validator: PrimaryRuleSetManifestValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryRuleSetManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rule set manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryRuleSetManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rule set manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryRuleSetManifestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rule set manifest {code} not found")
        result = self.engine.evaluate(item)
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


def new_primary_rule_set_manifest_manager(
    store: PrimaryRuleSetManifestStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryRuleSetManifestManager:
    return PrimaryRuleSetManifestManager(
        store=store,
        validator=default_primary_rule_set_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_rule_set_manifest_engine(flags),
    )


def probe_primary_rule_set_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-rule-set-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_rule_set_manifest_code(code: str) -> str:
    """Puts a primary rule set manifest code in its canonical PRSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRSM-"):
        return clean
    return f"PRSM-{clean.replace(' ', '-')}"


def merge_primary_rule_set_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_rule_set_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
