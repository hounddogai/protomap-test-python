"""Lenient classification overrides: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientClassificationOverrideStatus(StrEnum):
    """Where a lenient classification override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientClassificationOverride:
    """One lenient classification override, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    minimum: float
    column: str
    status: LenientClassificationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientClassificationOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientClassificationOverrideStatus) -> bool:
        match self.status:
            case LenientClassificationOverrideStatus.PROPOSED:
                match next_:
                    case LenientClassificationOverrideStatus.APPROVED | LenientClassificationOverrideStatus.WITHDRAWN:
                        return True
                return False
            case LenientClassificationOverrideStatus.APPROVED:
                match next_:
                    case LenientClassificationOverrideStatus.REJECTED | LenientClassificationOverrideStatus.WITHDRAWN:
                        return True
                return False
            case LenientClassificationOverrideStatus.REJECTED:
                match next_:
                    case LenientClassificationOverrideStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientClassificationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient classification override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_volume(self) -> float:
        return round(self.discount * self.minimum, 2)

    def copy(self) -> LenientClassificationOverride:
        return LenientClassificationOverride(
            code=self.code,
            name=self.name,
            discount=self.discount,
            minimum=self.minimum,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_classification_override(code: str, name: str) -> LenientClassificationOverride:
    """Starts a lenient classification override in status proposed."""
    return LenientClassificationOverride(
        code=code,
        name=name,
        discount=0.0,
        minimum=0.0,
        column="",
        status=LenientClassificationOverrideStatus.PROPOSED,
    )


class LenientClassificationOverrideRule(Protocol):
    """A rule a lenient classification override must pass. Check returns its problems, or none."""

    def check(self, item: LenientClassificationOverride) -> list[str]: ...


@dataclass
class LenientClassificationOverrideRequiredColumnRule:
    message: str

    def check(self, item: LenientClassificationOverride) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientClassificationOverrideCodePrefixRule:
    prefix: str

    def check(self, item: LenientClassificationOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientClassificationOverrideColumnLengthRule:
    max_length: int

    def check(self, item: LenientClassificationOverride) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientClassificationOverrideValidator:
    """Runs every rule of a lenient classification override."""

    rules: list[LenientClassificationOverrideRule]

    def validate(self, item: LenientClassificationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientClassificationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientClassificationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_classification_override_validator() -> LenientClassificationOverrideValidator:
    return LenientClassificationOverrideValidator(
        rules=[LenientClassificationOverrideRequiredColumnRule(message="lenient classification override needs a value"), LenientClassificationOverrideCodePrefixRule(prefix="ACM"), LenientClassificationOverrideColumnLengthRule(max_length=64)],
    )


class LenientClassificationOverrideStore(Protocol):
    """Keeps lenient classification overrides by code."""

    def find(self, code: str) -> LenientClassificationOverride | None: ...

    def save(self, item: LenientClassificationOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientClassificationOverride]: ...


@dataclass
class MemoryLenientClassificationOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientClassificationOverride]
    order: list[str]

    def find(self, code: str) -> LenientClassificationOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientClassificationOverride) -> None:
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

    def list(self) -> list[LenientClassificationOverride]:
        out: list[LenientClassificationOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_classification_override_store() -> LenientClassificationOverrideStore:
    return MemoryLenientClassificationOverrideStore(items={}, order=[])


@dataclass
class CachedLenientClassificationOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientClassificationOverrideStore
    entries: dict[str, LenientClassificationOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientClassificationOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientClassificationOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientClassificationOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientClassificationOverride]:
        return self.inner.list()


def new_cached_lenient_classification_override_store(
    inner: MemoryLenientClassificationOverrideStore,
    ttl: int,
    clock: Clock,
) -> LenientClassificationOverrideStore:
    return CachedLenientClassificationOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientClassificationOverrideQuery:
    """Selects lenient classification overrides. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientClassificationOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientClassificationOverride]) -> list[LenientClassificationOverride]:
        matched: list[LenientClassificationOverride] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_classification_overrides(
    store: LenientClassificationOverrideStore,
    query: LenientClassificationOverrideQuery,
) -> list[LenientClassificationOverride]:
    return query.apply(store.list())


class LenientClassificationOverrideStep(Protocol):
    """One step of the lenient classification override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientClassificationOverride, value: float) -> float: ...


@dataclass
class RoundingLenientClassificationOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientClassificationOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLenientClassificationOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientClassificationOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameLenientClassificationOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientClassificationOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLenientClassificationOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientClassificationOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLenientClassificationOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientClassificationOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientClassificationOverrideMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: LenientClassificationOverride, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class LenientClassificationOverrideEngine:
    """Runs the lenient classification override steps in order and keeps a trace of each."""

    steps: list[LenientClassificationOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientClassificationOverride) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[LenientClassificationOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_classification_override_engine() -> LenientClassificationOverrideEngine:
    return LenientClassificationOverrideEngine(
        steps=[RoundingLenientClassificationOverrideAdjuster(step=0.05), PercentLenientClassificationOverrideAdjuster(percent=9.3), NameLenientClassificationOverrideAdjuster(factors={"central": 1.4, "east": 0.85, "west": 0.91}), CapLenientClassificationOverrideAdjuster(cap=24555.0), MinimumLenientClassificationOverrideAdjuster(minimum=35.7), LenientClassificationOverrideMinimumOffsetAdjuster(weight=1.32)],
        trace=[],
        floor=1.5,
        ceiling=22171.3,
    )


@dataclass
class LenientClassificationOverrideView:
    """How screens and exports show a lenient classification override."""

    code: str
    name: str
    discount_text: str
    minimum: str
    column_text: str
    status_label: str


def to_lenient_classification_override_view(
    item: LenientClassificationOverride,
) -> LenientClassificationOverrideView:
    return LenientClassificationOverrideView(
        code=item.code,
        name=item.name,
        discount_text=format(item.discount, ".2f"),
        minimum=format(item.minimum, ".2f"),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_classification_override_views(
    items: list[LenientClassificationOverride],
) -> list[LenientClassificationOverrideView]:
    views: list[LenientClassificationOverrideView] = []
    for item in items:
        views.append(to_lenient_classification_override_view(item))
    return views


def sum_lenient_classification_override_view(view: LenientClassificationOverrideView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_minimum = float(view.minimum)
    return parsed_discount + parsed_minimum


@dataclass
class LenientClassificationOverrideManager:
    """Moves lenient classification overrides through their life cycle and keeps a journal of what it did."""

    store: LenientClassificationOverrideStore
    validator: LenientClassificationOverrideValidator
    clock: Clock
    journal: list[str]
    engine: LenientClassificationOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient classification override {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientClassificationOverrideStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient classification override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientClassificationOverrideStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient classification override {code} not found")
        result = self.engine.price(item)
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


def new_lenient_classification_override_manager(
    store: LenientClassificationOverrideStore,
    clock: Clock,
) -> LenientClassificationOverrideManager:
    return LenientClassificationOverrideManager(
        store=store,
        validator=default_lenient_classification_override_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_classification_override_engine(),
    )


def probe_lenient_classification_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-classification-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_lenient_classification_override_code(code: str) -> str:
    """Puts a lenient classification override code in its canonical LCO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCO-"):
        return clean
    return f"LCO-{clean.replace(' ', '-')}"
