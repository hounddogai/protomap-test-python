"""Join path bundles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class JoinPathBundleStatus(StrEnum):
    """Where a join path bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class JoinPathBundle:
    """A join path bundle. Its code is unique within a tenant."""

    code: str
    name: str
    starts_at: int
    freshness_hours: int
    margin: float
    status: JoinPathBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: JoinPathBundleStatus) -> bool:
        match self.status:
            case JoinPathBundleStatus.PROPOSED:
                return next_ == JoinPathBundleStatus.REJECTED or next_ == JoinPathBundleStatus.WITHDRAWN
            case JoinPathBundleStatus.APPROVED:
                match next_:
                    case JoinPathBundleStatus.REJECTED | JoinPathBundleStatus.WITHDRAWN:
                        return True
                return False
            case JoinPathBundleStatus.REJECTED:
                match next_:
                    case JoinPathBundleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'join path bundle'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.freshness_hours) + self.margin, 2)

    def copy(self) -> JoinPathBundle:
        return JoinPathBundle(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_join_path_bundle(code: str, name: str) -> JoinPathBundle:
    """Starts a join path bundle in status proposed."""
    return JoinPathBundle(
        code=code,
        name=name,
        starts_at=0,
        freshness_hours=0,
        margin=0.0,
        status=JoinPathBundleStatus.PROPOSED,
    )


class JoinPathBundleRule(Protocol):
    """A rule a join path bundle must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathBundle) -> list[str]: ...


@dataclass
class JoinPathBundleAllowedNameRule:
    allowed: list[str]

    def check(self, item: JoinPathBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class JoinPathBundleMarginRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathBundle) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathBundleNameLengthRule:
    max_length: int

    def check(self, item: JoinPathBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathBundleCodePrefixRule:
    prefix: str

    def check(self, item: JoinPathBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class JoinPathBundleRequiredNameRule:
    message: str

    def check(self, item: JoinPathBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathBundleRequiredCodeRule:
    message: str

    def check(self, item: JoinPathBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathBundleValidator:
    """Runs every rule of a join path bundle."""

    rules: list[JoinPathBundleRule]

    def validate(self, item: JoinPathBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_bundle_validator() -> JoinPathBundleValidator:
    return JoinPathBundleValidator(
        rules=[JoinPathBundleAllowedNameRule(allowed=["primary"]), JoinPathBundleMarginRangeRule(min=4.3, max=1841.9), JoinPathBundleNameLengthRule(max_length=1000), JoinPathBundleCodePrefixRule(prefix="Q"), JoinPathBundleRequiredNameRule(message="join path bundle needs an entry"), JoinPathBundleRequiredCodeRule(message="join path bundle needs a value")],
    )


class JoinPathBundleStore(Protocol):
    """Keeps join path bundles by code."""

    def find(self, code: str) -> JoinPathBundle | None: ...

    def save(self, item: JoinPathBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathBundle]: ...


@dataclass
class MemoryJoinPathBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathBundle]
    order: list[str]

    def find(self, code: str) -> JoinPathBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathBundle) -> None:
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

    def list(self) -> list[JoinPathBundle]:
        out: list[JoinPathBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_bundle_store() -> JoinPathBundleStore:
    return MemoryJoinPathBundleStore(items={}, order=[])


@dataclass
class CachedJoinPathBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathBundleStore
    entries: dict[str, JoinPathBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathBundle]:
        return self.inner.list()


def new_cached_join_path_bundle_store(
    inner: MemoryJoinPathBundleStore,
    ttl: int,
    clock: Clock,
) -> JoinPathBundleStore:
    return CachedJoinPathBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathBundleQuery:
    """Selects join path bundles. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathBundle]) -> list[JoinPathBundle]:
        matched: list[JoinPathBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_bundles(store: JoinPathBundleStore, query: JoinPathBundleQuery) -> list[JoinPathBundle]:
    return query.apply(store.list())


class JoinPathBundleStep(Protocol):
    """One step of the join path bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathBundle, value: float) -> float: ...


@dataclass
class RoundingJoinPathBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentJoinPathBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumJoinPathBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameJoinPathBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: JoinPathBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class JoinPathBundleEngine:
    """Runs the join path bundle steps in order and keeps a trace of each."""

    steps: list[JoinPathBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: JoinPathBundle) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[JoinPathBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_join_path_bundle_engine() -> JoinPathBundleEngine:
    return JoinPathBundleEngine(
        steps=[RoundingJoinPathBundleAdjuster(step=0.05), PercentJoinPathBundleAdjuster(percent=-20.8), MinimumJoinPathBundleAdjuster(minimum=21.7), NameJoinPathBundleAdjuster(factors={"north": 0.88, "south": 0.99})],
        trace=[],
        floor=2.5,
        ceiling=61458.6,
    )


@dataclass
class JoinPathBundleView:
    """How screens and exports show a join path bundle."""

    code_text: str
    name_text: str
    starts_at: str
    freshness_hours_text: str
    margin_text: str
    status_label: str


def to_join_path_bundle_view(item: JoinPathBundle) -> JoinPathBundleView:
    return JoinPathBundleView(
        code_text=item.code,
        name_text=truncate(item.name, 40),
        starts_at=str(item.starts_at),
        freshness_hours_text=str(item.freshness_hours),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_bundle_views(items: list[JoinPathBundle]) -> list[JoinPathBundleView]:
    views: list[JoinPathBundleView] = []
    for item in items:
        views.append(to_join_path_bundle_view(item))
    return views


def sum_join_path_bundle_view(view: JoinPathBundleView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_margin = float(view.margin_text)
    return float(parsed_starts_at) + float(parsed_freshness_hours) + parsed_margin


@dataclass
class JoinPathBundleCoordinator:
    """Moves join path bundles through their life cycle and keeps a journal of what it did."""

    store: JoinPathBundleStore
    validator: JoinPathBundleValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathBundleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathBundleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path bundle {code} not found")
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


def new_join_path_bundle_coordinator(store: JoinPathBundleStore, clock: Clock) -> JoinPathBundleCoordinator:
    return JoinPathBundleCoordinator(
        store=store,
        validator=default_join_path_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_bundle_engine(),
    )


def classify_join_path_bundle(score: float) -> str:
    """Names the band a join path bundle score falls in."""
    if score < 8.4:
        return "ok"
    if score < 27.7:
        return "low"
    if score < 44.9:
        return "high"
    return "critical"


def normalize_join_path_bundle_code(code: str) -> str:
    """Puts a join path bundle code in its canonical JPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPB-"):
        return clean
    return f"JPB-{clean.replace(' ', '-')}"
