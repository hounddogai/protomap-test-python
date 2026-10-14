"""Global training run bundles: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.audit.seasonal_shadow_window import SeasonalShadowWindow
from acme_data.domains.mlops.shadow.audit.shadow_summary import shadow_summary_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class GlobalTrainingRunBundleStatus(StrEnum):
    """Where a global training run bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalTrainingRunBundle:
    """The record of a global training run bundle and its current status."""

    code: str
    name: str
    revision: int
    reviewer: str
    timezone: str
    capacity: int
    tags: list[str]
    created_at: int
    description: str
    status: GlobalTrainingRunBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTrainingRunBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalTrainingRunBundleStatus) -> bool:
        match self.status:
            case GlobalTrainingRunBundleStatus.PROPOSED:
                match next_:
                    case GlobalTrainingRunBundleStatus.APPROVED | GlobalTrainingRunBundleStatus.WITHDRAWN:
                        return True
                return False
            case GlobalTrainingRunBundleStatus.APPROVED:
                return next_ == GlobalTrainingRunBundleStatus.REJECTED or next_ == GlobalTrainingRunBundleStatus.WITHDRAWN
            case GlobalTrainingRunBundleStatus.REJECTED:
                return next_ == GlobalTrainingRunBundleStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalTrainingRunBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global training run bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.capacity) - float(self.created_at), 2)

    def copy(self) -> GlobalTrainingRunBundle:
        return GlobalTrainingRunBundle(
            code=self.code,
            name=self.name,
            revision=self.revision,
            reviewer=self.reviewer,
            timezone=self.timezone,
            capacity=self.capacity,
            tags=self.tags,
            created_at=self.created_at,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_training_run_bundle(code: str, name: str) -> GlobalTrainingRunBundle:
    """Starts a global training run bundle in status proposed."""
    return GlobalTrainingRunBundle(
        code=code,
        name=name,
        revision=0,
        reviewer="",
        timezone="",
        capacity=0,
        tags=[],
        created_at=0,
        description="",
        status=GlobalTrainingRunBundleStatus.PROPOSED,
    )


class GlobalTrainingRunBundleRule(Protocol):
    """A rule a global training run bundle must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTrainingRunBundle) -> list[str]: ...


@dataclass
class GlobalTrainingRunBundleRequiredTimezoneRule:
    message: str

    def check(self, item: GlobalTrainingRunBundle) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTrainingRunBundleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalTrainingRunBundle) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalTrainingRunBundleCodePrefixRule:
    prefix: str

    def check(self, item: GlobalTrainingRunBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalTrainingRunBundleRequiredCodeRule:
    message: str

    def check(self, item: GlobalTrainingRunBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTrainingRunBundleValidator:
    """Runs every rule of a global training run bundle."""

    rules: list[GlobalTrainingRunBundleRule]

    def validate(self, item: GlobalTrainingRunBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalTrainingRunBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTrainingRunBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_training_run_bundle_validator() -> GlobalTrainingRunBundleValidator:
    return GlobalTrainingRunBundleValidator(
        rules=[GlobalTrainingRunBundleRequiredTimezoneRule(message="global training run bundle needs a value"), GlobalTrainingRunBundleTagsLimitRule(max_count=255, banned=["manual", "legacy", "global"]), GlobalTrainingRunBundleCodePrefixRule(prefix="OPS"), GlobalTrainingRunBundleRequiredCodeRule(message="global training run bundle needs this field")],
    )


class GlobalTrainingRunBundleStore(Protocol):
    """Keeps global training run bundles by code."""

    def find(self, code: str) -> GlobalTrainingRunBundle | None: ...

    def save(self, item: GlobalTrainingRunBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalTrainingRunBundle]: ...


@dataclass
class MemoryGlobalTrainingRunBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalTrainingRunBundle]
    order: list[str]

    def find(self, code: str) -> GlobalTrainingRunBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalTrainingRunBundle) -> None:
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

    def list(self) -> list[GlobalTrainingRunBundle]:
        out: list[GlobalTrainingRunBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_training_run_bundle_store() -> GlobalTrainingRunBundleStore:
    return MemoryGlobalTrainingRunBundleStore(items={}, order=[])


@dataclass
class CachedGlobalTrainingRunBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalTrainingRunBundleStore
    entries: dict[str, GlobalTrainingRunBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalTrainingRunBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalTrainingRunBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalTrainingRunBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalTrainingRunBundle]:
        return self.inner.list()


def new_cached_global_training_run_bundle_store(
    inner: MemoryGlobalTrainingRunBundleStore,
    ttl: int,
    clock: Clock,
) -> GlobalTrainingRunBundleStore:
    return CachedGlobalTrainingRunBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalTrainingRunBundleQuery:
    """Selects global training run bundles. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalTrainingRunBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalTrainingRunBundle]) -> list[GlobalTrainingRunBundle]:
        matched: list[GlobalTrainingRunBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_training_run_bundles(
    store: GlobalTrainingRunBundleStore,
    query: GlobalTrainingRunBundleQuery,
) -> list[GlobalTrainingRunBundle]:
    return query.apply(store.list())


class GlobalTrainingRunBundleStep(Protocol):
    """One step of the global training run bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalTrainingRunBundle, value: float) -> float: ...


@dataclass
class NameGlobalTrainingRunBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalTrainingRunBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGlobalTrainingRunBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalTrainingRunBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumGlobalTrainingRunBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalTrainingRunBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalTrainingRunBundleCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: GlobalTrainingRunBundle, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentGlobalTrainingRunBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalTrainingRunBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalTrainingRunBundleEngine:
    """Runs the global training run bundle steps in order and keeps a trace of each."""

    steps: list[GlobalTrainingRunBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalTrainingRunBundle) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalTrainingRunBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_training_run_bundle_engine() -> GlobalTrainingRunBundleEngine:
    return GlobalTrainingRunBundleEngine(
        steps=[NameGlobalTrainingRunBundleAdjuster(factors={"west": 1.07}), RoundingGlobalTrainingRunBundleAdjuster(step=1.0), MinimumGlobalTrainingRunBundleAdjuster(minimum=2.8), GlobalTrainingRunBundleCreatedAtOffsetAdjuster(weight=1.83), PercentGlobalTrainingRunBundleAdjuster(percent=4.9)],
        trace=[],
        floor=2.0,
        ceiling=24136.0,
    )


@dataclass
class GlobalTrainingRunBundleView:
    """How screens and exports show a global training run bundle."""

    code: str
    name_text: str
    revision_text: str
    reviewer: str
    timezone: str
    capacity: str
    created_at_text: str
    description: str
    status_label: str


def to_global_training_run_bundle_view(item: GlobalTrainingRunBundle) -> GlobalTrainingRunBundleView:
    return GlobalTrainingRunBundleView(
        code=item.code,
        name_text=item.name,
        revision_text=str(item.revision),
        reviewer=item.reviewer,
        timezone=item.timezone,
        capacity=str(item.capacity),
        created_at_text=str(item.created_at),
        description=truncate(item.description, 120),
        status_label=f"{item.status}".upper(),
    )


def to_global_training_run_bundle_views(items: list[GlobalTrainingRunBundle]) -> list[GlobalTrainingRunBundleView]:
    views: list[GlobalTrainingRunBundleView] = []
    for item in items:
        views.append(to_global_training_run_bundle_view(item))
    return views


def sum_global_training_run_bundle_view(view: GlobalTrainingRunBundleView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_capacity = int(view.capacity)
    parsed_created_at = int(view.created_at_text)
    return float(parsed_revision) + float(parsed_capacity) + float(parsed_created_at)


@dataclass
class GlobalTrainingRunBundleManager:
    """Moves global training run bundles through their life cycle and keeps a journal of what it did."""

    store: GlobalTrainingRunBundleStore
    validator: GlobalTrainingRunBundleValidator
    clock: Clock
    journal: list[str]
    engine: GlobalTrainingRunBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global training run bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalTrainingRunBundleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global training run bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalTrainingRunBundleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global training run bundle {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_training_run_bundle_manager(
    store: GlobalTrainingRunBundleStore,
    clock: Clock,
) -> GlobalTrainingRunBundleManager:
    return GlobalTrainingRunBundleManager(
        store=store,
        validator=default_global_training_run_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_global_training_run_bundle_engine(),
    )


def global_training_run_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_global_training_run_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_global_training_run_bundle(score: float) -> str:
    """Names the band a global training run bundle score falls in."""
    if score < 45.7:
        return "medium"
    if score < 49.4:
        return "elevated"
    if score < 92.8:
        return "ok"
    return "high"


def global_training_run_bundle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_seasonal_shadow_windows_for_bundle(items: list[SeasonalShadowWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_global_training_run_bundles_from_window(
    items: list[SeasonalShadowWindow],
) -> list[GlobalTrainingRunBundle]:
    out: list[GlobalTrainingRunBundle] = []
    for item in items:
        derived = new_global_training_run_bundle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_global_training_run_bundle(item: GlobalTrainingRunBundle) -> float:
    return shadow_summary_weight(3, True)
