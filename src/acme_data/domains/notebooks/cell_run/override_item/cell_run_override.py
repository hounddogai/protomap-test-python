"""Cell run overrides: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CellRunOverrideStatus(StrEnum):
    """Where a cell run override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CellRunOverride:
    """The record of a cell run override and its current status."""

    code: str
    name: str
    checksum: str
    discount: float
    feature_name: str
    visible: bool
    quantity: int
    approved: bool
    updated_at: int
    currency: str
    drift: float
    status: CellRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CellRunOverrideStatus) -> bool:
        match self.status:
            case CellRunOverrideStatus.PROPOSED:
                return next_ == CellRunOverrideStatus.APPROVED
            case CellRunOverrideStatus.APPROVED:
                match next_:
                    case CellRunOverrideStatus.REJECTED | CellRunOverrideStatus.WITHDRAWN:
                        return True
                return False
            case CellRunOverrideStatus.REJECTED:
                return next_ == CellRunOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: CellRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_load(self) -> float:
        return round(self.discount - float(self.quantity), 2)

    def copy(self) -> CellRunOverride:
        return CellRunOverride(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            discount=self.discount,
            feature_name=self.feature_name,
            visible=self.visible,
            quantity=self.quantity,
            approved=self.approved,
            updated_at=self.updated_at,
            currency=self.currency,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cell_run_override(code: str, name: str) -> CellRunOverride:
    """Starts a cell run override in status proposed."""
    return CellRunOverride(
        code=code,
        name=name,
        checksum="",
        discount=0.0,
        feature_name="",
        visible=False,
        quantity=0,
        approved=False,
        updated_at=0,
        currency="",
        drift=0.0,
        status=CellRunOverrideStatus.PROPOSED,
    )


class CellRunOverrideRule(Protocol):
    """A rule a cell run override must pass. Check returns its problems, or none."""

    def check(self, item: CellRunOverride) -> list[str]: ...


@dataclass
class CellRunOverrideDiscountRangeRule:
    min: float
    max: float

    def check(self, item: CellRunOverride) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunOverrideAllowedNameRule:
    allowed: list[str]

    def check(self, item: CellRunOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class CellRunOverrideDriftRangeRule:
    min: float
    max: float

    def check(self, item: CellRunOverride) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunOverrideRequiredCodeRule:
    message: str

    def check(self, item: CellRunOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunOverrideChecksumLengthRule:
    max_length: int

    def check(self, item: CellRunOverride) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunOverrideValidator:
    """Runs every rule of a cell run override."""

    rules: list[CellRunOverrideRule]

    def validate(self, item: CellRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_override_validator() -> CellRunOverrideValidator:
    return CellRunOverrideValidator(
        rules=[CellRunOverrideDiscountRangeRule(min=4.3, max=234.6), CellRunOverrideAllowedNameRule(allowed=["regional"]), CellRunOverrideDriftRangeRule(min=6.6, max=4566.2), CellRunOverrideRequiredCodeRule(message="cell run override needs a value"), CellRunOverrideChecksumLengthRule(max_length=86400)],
    )


class CellRunOverrideStore(Protocol):
    """Keeps cell run overrides by code."""

    def find(self, code: str) -> CellRunOverride | None: ...

    def save(self, item: CellRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunOverride]: ...


@dataclass
class MemoryCellRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunOverride]
    order: list[str]

    def find(self, code: str) -> CellRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunOverride) -> None:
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

    def list(self) -> list[CellRunOverride]:
        out: list[CellRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_override_store() -> CellRunOverrideStore:
    return MemoryCellRunOverrideStore(items={}, order=[])


@dataclass
class CachedCellRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunOverrideStore
    entries: dict[str, CellRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunOverride]:
        return self.inner.list()


def new_cached_cell_run_override_store(
    inner: MemoryCellRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> CellRunOverrideStore:
    return CachedCellRunOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunOverrideQuery:
    """Selects cell run overrides. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunOverride]) -> list[CellRunOverride]:
        matched: list[CellRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_overrides(store: CellRunOverrideStore, query: CellRunOverrideQuery) -> list[CellRunOverride]:
    return query.apply(store.list())


class CellRunOverrideFactor(Protocol):
    """One step of the cell run override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunOverride, value: float) -> float: ...


@dataclass
class PercentCellRunOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCellRunOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCellRunOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CellRunOverrideEngine:
    """Runs the cell run override steps in order and keeps a trace of each."""

    steps: list[CellRunOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CellRunOverride) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cell_run_override_engine(flags: Registry) -> CellRunOverrideEngine:
    return CellRunOverrideEngine(
        steps=[PercentCellRunOverrideAdjuster(percent=-2.6), FlaggedCellRunOverrideAdjuster(flags=flags, flag="cell-run-override-strict", percent=-7.6), CapCellRunOverrideAdjuster(cap=6063.0)],
        trace=[],
        floor=2.3,
        ceiling=7112.3,
    )


@dataclass
class CellRunOverrideView:
    """How screens and exports show a cell run override."""

    code: str
    name: str
    checksum: str
    discount: str
    feature_name: str
    visible: str
    quantity: str
    approved: str
    updated_at_text: str
    currency_text: str
    drift: str
    status_label: str


def to_cell_run_override_view(item: CellRunOverride) -> CellRunOverrideView:
    return CellRunOverrideView(
        code=item.code,
        name=truncate(item.name, 64),
        checksum=item.checksum,
        discount=format(item.discount, ".2f"),
        feature_name=truncate(item.feature_name, 80),
        visible=f"{item.visible}",
        quantity=str(item.quantity),
        approved=f"{item.approved}",
        updated_at_text=str(item.updated_at),
        currency_text=item.currency,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_override_views(items: list[CellRunOverride]) -> list[CellRunOverrideView]:
    views: list[CellRunOverrideView] = []
    for item in items:
        views.append(to_cell_run_override_view(item))
    return views


def sum_cell_run_override_view(view: CellRunOverrideView) -> float:
    parsed_discount = float(view.discount)
    parsed_quantity = int(view.quantity)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_discount + float(parsed_quantity) + float(parsed_updated_at)


@dataclass
class CellRunOverrideManager:
    """Moves cell run overrides through their life cycle and keeps a journal of what it did."""

    store: CellRunOverrideStore
    validator: CellRunOverrideValidator
    clock: Clock
    journal: list[str]
    engine: CellRunOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run override {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunOverrideStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunOverrideStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run override {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_cell_run_override_manager(
    store: CellRunOverrideStore,
    clock: Clock,
    flags: Registry,
) -> CellRunOverrideManager:
    return CellRunOverrideManager(
        store=store,
        validator=default_cell_run_override_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_override_engine(flags),
    )


def probe_cell_run_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_cell_run_override(score: float) -> str:
    """Names the band a cell run override score falls in."""
    if score < 11.3:
        return "minimal"
    if score < 50.0:
        return "medium"
    if score < 52.5:
        return "critical"
    return "watch"
