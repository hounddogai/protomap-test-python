"""Global certification bundles: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalCertificationBundleStatus(StrEnum):
    """Where a global certification bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalCertificationBundle:
    """A global certification bundle as the certification team keeps it."""

    code: str
    label: str
    starts_at: int
    unit: str
    attributes: dict[str, str]
    status: GlobalCertificationBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCertificationBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalCertificationBundleStatus) -> bool:
        match self.status:
            case GlobalCertificationBundleStatus.NEW:
                match next_:
                    case GlobalCertificationBundleStatus.RUNNING:
                        return True
                return False
            case GlobalCertificationBundleStatus.QUEUED:
                match next_:
                    case GlobalCertificationBundleStatus.RUNNING:
                        return True
                return False
            case GlobalCertificationBundleStatus.RUNNING:
                match next_:
                    case GlobalCertificationBundleStatus.FAILED:
                        return True
                return False
            case GlobalCertificationBundleStatus.DONE:
                return next_ == GlobalCertificationBundleStatus.FAILED
        return False

    def move_to(self, next_: GlobalCertificationBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global certification bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'global certification bundle'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> GlobalCertificationBundle:
        return GlobalCertificationBundle(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            unit=self.unit,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_certification_bundle(code: str, label: str) -> GlobalCertificationBundle:
    """Starts a global certification bundle in status new."""
    return GlobalCertificationBundle(
        code=code,
        label=label,
        starts_at=0,
        unit="",
        attributes={},
        status=GlobalCertificationBundleStatus.NEW,
    )


class GlobalCertificationBundleRule(Protocol):
    """A rule a global certification bundle must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCertificationBundle) -> list[str]: ...


@dataclass
class GlobalCertificationBundleCodePrefixRule:
    prefix: str

    def check(self, item: GlobalCertificationBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalCertificationBundleCodeLengthRule:
    max_length: int

    def check(self, item: GlobalCertificationBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCertificationBundleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCertificationBundle) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCertificationBundleRequiredUnitRule:
    message: str

    def check(self, item: GlobalCertificationBundle) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCertificationBundleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalCertificationBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class GlobalCertificationBundleValidator:
    """Runs every rule of a global certification bundle."""

    rules: list[GlobalCertificationBundleRule]

    def validate(self, item: GlobalCertificationBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalCertificationBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCertificationBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_certification_bundle_validator() -> GlobalCertificationBundleValidator:
    return GlobalCertificationBundleValidator(
        rules=[GlobalCertificationBundleCodePrefixRule(prefix="X"), GlobalCertificationBundleCodeLengthRule(max_length=16), GlobalCertificationBundleStartsAtRangeRule(min=64, max=255), GlobalCertificationBundleRequiredUnitRule(message="global certification bundle needs a value"), GlobalCertificationBundleAllowedLabelRule(allowed=["scheduled", "tiered"])],
    )


class GlobalCertificationBundleStore(Protocol):
    """Keeps global certification bundles by code."""

    def find(self, code: str) -> GlobalCertificationBundle | None: ...

    def save(self, item: GlobalCertificationBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCertificationBundle]: ...


@dataclass
class MemoryGlobalCertificationBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCertificationBundle]
    order: list[str]

    def find(self, code: str) -> GlobalCertificationBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCertificationBundle) -> None:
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

    def list(self) -> list[GlobalCertificationBundle]:
        out: list[GlobalCertificationBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_certification_bundle_store() -> GlobalCertificationBundleStore:
    return MemoryGlobalCertificationBundleStore(items={}, order=[])


@dataclass
class CachedGlobalCertificationBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCertificationBundleStore
    entries: dict[str, GlobalCertificationBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCertificationBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCertificationBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCertificationBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCertificationBundle]:
        return self.inner.list()


def new_cached_global_certification_bundle_store(
    inner: MemoryGlobalCertificationBundleStore,
    ttl: int,
    clock: Clock,
) -> GlobalCertificationBundleStore:
    return CachedGlobalCertificationBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCertificationBundleQuery:
    """Selects global certification bundles. Empty fields match all."""

    unit: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCertificationBundle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCertificationBundle]) -> list[GlobalCertificationBundle]:
        matched: list[GlobalCertificationBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_certification_bundles(
    store: GlobalCertificationBundleStore,
    query: GlobalCertificationBundleQuery,
) -> list[GlobalCertificationBundle]:
    return query.apply(store.list())


class GlobalCertificationBundleStep(Protocol):
    """One step of the global certification bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCertificationBundle, value: float) -> float: ...


@dataclass
class CapGlobalCertificationBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalCertificationBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlobalCertificationBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalCertificationBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalCertificationBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCertificationBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalCertificationBundleStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: GlobalCertificationBundle, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class MinimumGlobalCertificationBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalCertificationBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalCertificationBundleEngine:
    """Runs the global certification bundle steps in order and keeps a trace of each."""

    steps: list[GlobalCertificationBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalCertificationBundle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalCertificationBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_certification_bundle_engine(flags: Registry) -> GlobalCertificationBundleEngine:
    return GlobalCertificationBundleEngine(
        steps=[CapGlobalCertificationBundleAdjuster(cap=16968.0), PercentGlobalCertificationBundleAdjuster(percent=-19.7), FlaggedGlobalCertificationBundleAdjuster(flags=flags, flag="global-certification-bundle-regional", percent=5.5), GlobalCertificationBundleStartsAtOffsetAdjuster(weight=0.13), MinimumGlobalCertificationBundleAdjuster(minimum=20.2)],
        trace=[],
        floor=2.9,
        ceiling=86764.4,
    )


@dataclass
class GlobalCertificationBundleView:
    """How screens and exports show a global certification bundle."""

    code_text: str
    label_text: str
    starts_at: str
    unit_text: str
    status_label: str


def to_global_certification_bundle_view(item: GlobalCertificationBundle) -> GlobalCertificationBundleView:
    return GlobalCertificationBundleView(
        code_text=item.code,
        label_text=item.label,
        starts_at=str(item.starts_at),
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_global_certification_bundle_views(
    items: list[GlobalCertificationBundle],
) -> list[GlobalCertificationBundleView]:
    views: list[GlobalCertificationBundleView] = []
    for item in items:
        views.append(to_global_certification_bundle_view(item))
    return views


def sum_global_certification_bundle_view(view: GlobalCertificationBundleView) -> float:
    parsed_starts_at = int(view.starts_at)
    return float(parsed_starts_at)


@dataclass
class GlobalCertificationBundleDesk:
    """Moves global certification bundles through their life cycle and keeps a journal of what it did."""

    store: GlobalCertificationBundleStore
    validator: GlobalCertificationBundleValidator
    clock: Clock
    journal: list[str]
    engine: GlobalCertificationBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global certification bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalCertificationBundleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global certification bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalCertificationBundleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global certification bundle {code} not found")
        result = self.engine.run(item)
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


def new_global_certification_bundle_desk(
    store: GlobalCertificationBundleStore,
    clock: Clock,
    flags: Registry,
) -> GlobalCertificationBundleDesk:
    return GlobalCertificationBundleDesk(
        store=store,
        validator=default_global_certification_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_global_certification_bundle_engine(flags),
    )


def global_certification_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_global_certification_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-certification-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_global_certification_bundle(score: float) -> str:
    """Names the band a global certification bundle score falls in."""
    if score < 65.5:
        return "low"
    if score < 81.6:
        return "minimal"
    if score < 84.6:
        return "medium"
    if score < 90.7:
        return "critical"
    return "high"


def global_certification_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
