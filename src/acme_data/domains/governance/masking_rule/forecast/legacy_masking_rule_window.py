"""Legacy masking rule windows: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class LegacyMaskingRuleWindowStatus(StrEnum):
    """Where a legacy masking rule window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyMaskingRuleWindow:
    """One legacy masking rule window, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    contact_email: str
    weight: float
    expires_at: int
    notes: str
    status: LegacyMaskingRuleWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMaskingRuleWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyMaskingRuleWindowStatus) -> bool:
        match self.status:
            case LegacyMaskingRuleWindowStatus.CREATED:
                match next_:
                    case LegacyMaskingRuleWindowStatus.VALIDATED:
                        return True
                return False
            case LegacyMaskingRuleWindowStatus.VALIDATED:
                match next_:
                    case LegacyMaskingRuleWindowStatus.RETIRED:
                        return True
                return False
            case LegacyMaskingRuleWindowStatus.PUBLISHED:
                return next_ == LegacyMaskingRuleWindowStatus.RETIRED
        return False

    def move_to(self, next_: LegacyMaskingRuleWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy masking rule window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy masking rule window'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.weight - float(self.expires_at), 2)

    def copy(self) -> LegacyMaskingRuleWindow:
        return LegacyMaskingRuleWindow(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            contact_email=self.contact_email,
            weight=self.weight,
            expires_at=self.expires_at,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_masking_rule_window(code: str, title: str) -> LegacyMaskingRuleWindow:
    """Starts a legacy masking rule window in status created."""
    return LegacyMaskingRuleWindow(
        code=code,
        title=title,
        dataset_id="",
        contact_email="",
        weight=0.0,
        expires_at=0,
        notes="",
        status=LegacyMaskingRuleWindowStatus.CREATED,
    )


class LegacyMaskingRuleWindowRule(Protocol):
    """A rule a legacy masking rule window must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMaskingRuleWindow) -> list[str]: ...


@dataclass
class LegacyMaskingRuleWindowCodeLengthRule:
    max_length: int

    def check(self, item: LegacyMaskingRuleWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMaskingRuleWindowDatasetIdLengthRule:
    max_length: int

    def check(self, item: LegacyMaskingRuleWindow) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMaskingRuleWindowCodePrefixRule:
    prefix: str

    def check(self, item: LegacyMaskingRuleWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyMaskingRuleWindowValidator:
    """Runs every rule of a legacy masking rule window."""

    rules: list[LegacyMaskingRuleWindowRule]

    def validate(self, item: LegacyMaskingRuleWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyMaskingRuleWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMaskingRuleWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_masking_rule_window_validator() -> LegacyMaskingRuleWindowValidator:
    return LegacyMaskingRuleWindowValidator(
        rules=[LegacyMaskingRuleWindowCodeLengthRule(max_length=32), LegacyMaskingRuleWindowDatasetIdLengthRule(max_length=86400), LegacyMaskingRuleWindowCodePrefixRule(prefix="ACM")],
    )


class LegacyMaskingRuleWindowStore(Protocol):
    """Keeps legacy masking rule windows by code."""

    def find(self, code: str) -> LegacyMaskingRuleWindow | None: ...

    def save(self, item: LegacyMaskingRuleWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMaskingRuleWindow]: ...


@dataclass
class MemoryLegacyMaskingRuleWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMaskingRuleWindow]
    order: list[str]

    def find(self, code: str) -> LegacyMaskingRuleWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMaskingRuleWindow) -> None:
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

    def list(self) -> list[LegacyMaskingRuleWindow]:
        out: list[LegacyMaskingRuleWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_masking_rule_window_store() -> LegacyMaskingRuleWindowStore:
    return MemoryLegacyMaskingRuleWindowStore(items={}, order=[])


@dataclass
class CachedLegacyMaskingRuleWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMaskingRuleWindowStore
    entries: dict[str, LegacyMaskingRuleWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMaskingRuleWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMaskingRuleWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMaskingRuleWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMaskingRuleWindow]:
        return self.inner.list()


def new_cached_legacy_masking_rule_window_store(
    inner: MemoryLegacyMaskingRuleWindowStore,
    ttl: int,
    clock: Clock,
) -> LegacyMaskingRuleWindowStore:
    return CachedLegacyMaskingRuleWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMaskingRuleWindowQuery:
    """Selects legacy masking rule windows. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMaskingRuleWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMaskingRuleWindow]) -> list[LegacyMaskingRuleWindow]:
        matched: list[LegacyMaskingRuleWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_masking_rule_windows(
    store: LegacyMaskingRuleWindowStore,
    query: LegacyMaskingRuleWindowQuery,
) -> list[LegacyMaskingRuleWindow]:
    return query.apply(store.list())


class LegacyMaskingRuleWindowStep(Protocol):
    """One step of the legacy masking rule window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyMaskingRuleWindow, value: float) -> float: ...


@dataclass
class FlaggedLegacyMaskingRuleWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyMaskingRuleWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyMaskingRuleWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyMaskingRuleWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyMaskingRuleWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyMaskingRuleWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyMaskingRuleWindowEngine:
    """Runs the legacy masking rule window steps in order and keeps a trace of each."""

    steps: list[LegacyMaskingRuleWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyMaskingRuleWindow) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyMaskingRuleWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_masking_rule_window_engine(flags: Registry) -> LegacyMaskingRuleWindowEngine:
    return LegacyMaskingRuleWindowEngine(
        steps=[FlaggedLegacyMaskingRuleWindowAdjuster(flags=flags, flag="legacy-masking-rule-window-strict", percent=-6.3), CapLegacyMaskingRuleWindowAdjuster(cap=22874.0), RoundingLegacyMaskingRuleWindowAdjuster(step=0.05)],
        trace=[],
        floor=3.5,
        ceiling=36646.8,
    )


@dataclass
class LegacyMaskingRuleWindowManager:
    """Moves legacy masking rule windows through their life cycle and keeps a journal of what it did."""

    store: LegacyMaskingRuleWindowStore
    validator: LegacyMaskingRuleWindowValidator
    clock: Clock
    journal: list[str]
    engine: LegacyMaskingRuleWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy masking rule window {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMaskingRuleWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy masking rule window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMaskingRuleWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy masking rule window {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_masking_rule_window_manager(
    store: LegacyMaskingRuleWindowStore,
    clock: Clock,
    flags: Registry,
) -> LegacyMaskingRuleWindowManager:
    return LegacyMaskingRuleWindowManager(
        store=store,
        validator=default_legacy_masking_rule_window_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_masking_rule_window_engine(flags),
    )


def legacy_masking_rule_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def legacy_masking_rule_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
