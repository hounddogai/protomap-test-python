"""Lenient masking rule manifests: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientMaskingRuleManifestStatus(StrEnum):
    """Where a lenient masking rule manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientMaskingRuleManifest:
    """One lenient masking rule manifest, with what the planners need to act on it."""

    code: str
    name: str
    attempts: int
    phone: str
    accuracy: float
    partition: str
    region: str
    grace_days: int
    row_count: int
    pinned: bool
    status: LenientMaskingRuleManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMaskingRuleManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientMaskingRuleManifestStatus) -> bool:
        match self.status:
            case LenientMaskingRuleManifestStatus.CREATED:
                match next_:
                    case LenientMaskingRuleManifestStatus.VALIDATED | LenientMaskingRuleManifestStatus.PUBLISHED:
                        return True
                return False
            case LenientMaskingRuleManifestStatus.VALIDATED:
                match next_:
                    case LenientMaskingRuleManifestStatus.PUBLISHED | LenientMaskingRuleManifestStatus.RETIRED:
                        return True
                return False
            case LenientMaskingRuleManifestStatus.PUBLISHED:
                match next_:
                    case LenientMaskingRuleManifestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMaskingRuleManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient masking rule manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient masking rule manifest'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.row_count) - float(self.grace_days), 2)

    def copy(self) -> LenientMaskingRuleManifest:
        return LenientMaskingRuleManifest(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            phone=self.phone,
            accuracy=self.accuracy,
            partition=self.partition,
            region=self.region,
            grace_days=self.grace_days,
            row_count=self.row_count,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_masking_rule_manifest(code: str, name: str) -> LenientMaskingRuleManifest:
    """Starts a lenient masking rule manifest in status created."""
    return LenientMaskingRuleManifest(
        code=code,
        name=name,
        attempts=0,
        phone="",
        accuracy=0.0,
        partition="",
        region="",
        grace_days=0,
        row_count=0,
        pinned=False,
        status=LenientMaskingRuleManifestStatus.CREATED,
    )


class LenientMaskingRuleManifestRule(Protocol):
    """A rule a lenient masking rule manifest must pass. Check returns its problems, or none."""

    def check(self, item: LenientMaskingRuleManifest) -> list[str]: ...


@dataclass
class LenientMaskingRuleManifestRequiredCodeRule:
    message: str

    def check(self, item: LenientMaskingRuleManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMaskingRuleManifestRequiredPartitionRule:
    message: str

    def check(self, item: LenientMaskingRuleManifest) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMaskingRuleManifestNameLengthRule:
    max_length: int

    def check(self, item: LenientMaskingRuleManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMaskingRuleManifestValidator:
    """Runs every rule of a lenient masking rule manifest."""

    rules: list[LenientMaskingRuleManifestRule]

    def validate(self, item: LenientMaskingRuleManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientMaskingRuleManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMaskingRuleManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_masking_rule_manifest_validator() -> LenientMaskingRuleManifestValidator:
    return LenientMaskingRuleManifestValidator(
        rules=[LenientMaskingRuleManifestRequiredCodeRule(message="lenient masking rule manifest needs a value"), LenientMaskingRuleManifestRequiredPartitionRule(message="lenient masking rule manifest needs this field"), LenientMaskingRuleManifestNameLengthRule(max_length=1000)],
    )


class LenientMaskingRuleManifestStore(Protocol):
    """Keeps lenient masking rule manifests by code."""

    def find(self, code: str) -> LenientMaskingRuleManifest | None: ...

    def save(self, item: LenientMaskingRuleManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMaskingRuleManifest]: ...


@dataclass
class MemoryLenientMaskingRuleManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMaskingRuleManifest]
    order: list[str]

    def find(self, code: str) -> LenientMaskingRuleManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMaskingRuleManifest) -> None:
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

    def list(self) -> list[LenientMaskingRuleManifest]:
        out: list[LenientMaskingRuleManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_masking_rule_manifest_store() -> LenientMaskingRuleManifestStore:
    return MemoryLenientMaskingRuleManifestStore(items={}, order=[])


@dataclass
class CachedLenientMaskingRuleManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMaskingRuleManifestStore
    entries: dict[str, LenientMaskingRuleManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMaskingRuleManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMaskingRuleManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMaskingRuleManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMaskingRuleManifest]:
        return self.inner.list()


def new_cached_lenient_masking_rule_manifest_store(
    inner: MemoryLenientMaskingRuleManifestStore,
    ttl: int,
    clock: Clock,
) -> LenientMaskingRuleManifestStore:
    return CachedLenientMaskingRuleManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMaskingRuleManifestQuery:
    """Selects lenient masking rule manifests. Empty fields match all."""

    region: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMaskingRuleManifest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMaskingRuleManifest]) -> list[LenientMaskingRuleManifest]:
        matched: list[LenientMaskingRuleManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_masking_rule_manifests(
    store: LenientMaskingRuleManifestStore,
    query: LenientMaskingRuleManifestQuery,
) -> list[LenientMaskingRuleManifest]:
    return query.apply(store.list())


class LenientMaskingRuleManifestStep(Protocol):
    """One step of the lenient masking rule manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientMaskingRuleManifest, value: float) -> float: ...


@dataclass
class TieredLenientMaskingRuleManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientMaskingRuleManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionLenientMaskingRuleManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: LenientMaskingRuleManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLenientMaskingRuleManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientMaskingRuleManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientMaskingRuleManifestRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: LenientMaskingRuleManifest, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class LenientMaskingRuleManifestEngine:
    """Runs the lenient masking rule manifest steps in order and keeps a trace of each."""

    steps: list[LenientMaskingRuleManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientMaskingRuleManifest) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientMaskingRuleManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_masking_rule_manifest_engine(flags: Registry) -> LenientMaskingRuleManifestEngine:
    return LenientMaskingRuleManifestEngine(
        steps=[TieredLenientMaskingRuleManifestAdjuster(bounds=[7437.0, 7709.0, 9270.0], rates=[0.83, 0.87, 0.88]), RegionLenientMaskingRuleManifestAdjuster(factors={"north": 1.25, "online": 0.91, "retail": 0.71}), FlaggedLenientMaskingRuleManifestAdjuster(flags=flags, flag="lenient-masking-rule-manifest-weighted", percent=-7.1), LenientMaskingRuleManifestRowCountOffsetAdjuster(weight=0.09)],
        trace=[],
        floor=2.6,
        ceiling=69755.6,
    )


@dataclass
class LenientMaskingRuleManifestView:
    """How screens and exports show a lenient masking rule manifest."""

    code: str
    name: str
    attempts_text: str
    phone: str
    accuracy: str
    partition: str
    region: str
    grace_days_text: str
    row_count_text: str
    pinned_text: str
    status_label: str


def to_lenient_masking_rule_manifest_view(item: LenientMaskingRuleManifest) -> LenientMaskingRuleManifestView:
    return LenientMaskingRuleManifestView(
        code=item.code,
        name=item.name,
        attempts_text=str(item.attempts),
        phone=item.phone,
        accuracy=format(item.accuracy, ".2f"),
        partition=item.partition,
        region=item.region,
        grace_days_text=str(item.grace_days),
        row_count_text=str(item.row_count),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_lenient_masking_rule_manifest_views(
    items: list[LenientMaskingRuleManifest],
) -> list[LenientMaskingRuleManifestView]:
    views: list[LenientMaskingRuleManifestView] = []
    for item in items:
        views.append(to_lenient_masking_rule_manifest_view(item))
    return views


def sum_lenient_masking_rule_manifest_view(view: LenientMaskingRuleManifestView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_accuracy = float(view.accuracy)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_attempts) + parsed_accuracy + float(parsed_grace_days)


@dataclass
class LenientMaskingRuleManifestDesk:
    """Moves lenient masking rule manifests through their life cycle and keeps a journal of what it did."""

    store: LenientMaskingRuleManifestStore
    validator: LenientMaskingRuleManifestValidator
    clock: Clock
    journal: list[str]
    engine: LenientMaskingRuleManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient masking rule manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientMaskingRuleManifestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient masking rule manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientMaskingRuleManifestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient masking rule manifest {code} not found")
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


def new_lenient_masking_rule_manifest_desk(
    store: LenientMaskingRuleManifestStore,
    clock: Clock,
    flags: Registry,
) -> LenientMaskingRuleManifestDesk:
    return LenientMaskingRuleManifestDesk(
        store=store,
        validator=default_lenient_masking_rule_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_masking_rule_manifest_engine(flags),
    )


def classify_lenient_masking_rule_manifest(score: float) -> str:
    """Names the band a lenient masking rule manifest score falls in."""
    if score < 5.2:
        return "ok"
    if score < 13.2:
        return "watch"
    if score < 53.7:
        return "medium"
    if score < 56.7:
        return "low"
    return "high"


def probe_lenient_masking_rule_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-masking-rule-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_masking_rule_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
