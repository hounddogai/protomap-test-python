"""Capped cursor mappings: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class CappedCursorMappingStatus(StrEnum):
    """Where a capped cursor mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedCursorMapping:
    """A capped cursor mapping. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    label: str
    column: str
    locale: str
    weight: float
    ratio: float
    archived: bool
    status: CappedCursorMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCursorMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedCursorMappingStatus) -> bool:
        match self.status:
            case CappedCursorMappingStatus.PROPOSED:
                return next_ == CappedCursorMappingStatus.APPROVED
            case CappedCursorMappingStatus.APPROVED:
                return next_ == CappedCursorMappingStatus.WITHDRAWN
            case CappedCursorMappingStatus.REJECTED:
                return next_ == CappedCursorMappingStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedCursorMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cursor mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped cursor mapping'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.ratio - self.weight, 2)

    def copy(self) -> CappedCursorMapping:
        return CappedCursorMapping(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            label=self.label,
            column=self.column,
            locale=self.locale,
            weight=self.weight,
            ratio=self.ratio,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_cursor_mapping(code: str, title: str) -> CappedCursorMapping:
    """Starts a capped cursor mapping in status proposed."""
    return CappedCursorMapping(
        code=code,
        title=title,
        bytes_scanned=0,
        label="",
        column="",
        locale="",
        weight=0.0,
        ratio=0.0,
        archived=False,
        status=CappedCursorMappingStatus.PROPOSED,
    )


class CappedCursorMappingRule(Protocol):
    """A rule a capped cursor mapping must pass. Check returns its problems, or none."""

    def check(self, item: CappedCursorMapping) -> list[str]: ...


@dataclass
class CappedCursorMappingRequiredTitleRule:
    message: str

    def check(self, item: CappedCursorMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCursorMappingTitleLengthRule:
    max_length: int

    def check(self, item: CappedCursorMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCursorMappingRequiredColumnRule:
    message: str

    def check(self, item: CappedCursorMapping) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCursorMappingRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedCursorMapping) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class CappedCursorMappingCodePrefixRule:
    prefix: str

    def check(self, item: CappedCursorMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedCursorMappingValidator:
    """Runs every rule of a capped cursor mapping."""

    rules: list[CappedCursorMappingRule]

    def validate(self, item: CappedCursorMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedCursorMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCursorMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cursor_mapping_validator() -> CappedCursorMappingValidator:
    return CappedCursorMappingValidator(
        rules=[CappedCursorMappingRequiredTitleRule(message="capped cursor mapping needs an entry"), CappedCursorMappingTitleLengthRule(max_length=80), CappedCursorMappingRequiredColumnRule(message="capped cursor mapping needs a value"), CappedCursorMappingRatioRangeRule(min=8.5, max=4394.7), CappedCursorMappingCodePrefixRule(prefix="X")],
    )


class CappedCursorMappingStore(Protocol):
    """Keeps capped cursor mappings by code."""

    def find(self, code: str) -> CappedCursorMapping | None: ...

    def save(self, item: CappedCursorMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCursorMapping]: ...


@dataclass
class MemoryCappedCursorMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCursorMapping]
    order: list[str]

    def find(self, code: str) -> CappedCursorMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCursorMapping) -> None:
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

    def list(self) -> list[CappedCursorMapping]:
        out: list[CappedCursorMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cursor_mapping_store() -> CappedCursorMappingStore:
    return MemoryCappedCursorMappingStore(items={}, order=[])


@dataclass
class CachedCappedCursorMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCursorMappingStore
    entries: dict[str, CappedCursorMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCursorMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCursorMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCursorMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCursorMapping]:
        return self.inner.list()


def new_cached_capped_cursor_mapping_store(
    inner: MemoryCappedCursorMappingStore,
    ttl: int,
    clock: Clock,
) -> CappedCursorMappingStore:
    return CachedCappedCursorMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCursorMappingQuery:
    """Selects capped cursor mappings. Empty fields match all."""

    locale: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCursorMapping) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCursorMapping]) -> list[CappedCursorMapping]:
        matched: list[CappedCursorMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cursor_mappings(
    store: CappedCursorMappingStore,
    query: CappedCursorMappingQuery,
) -> list[CappedCursorMapping]:
    return query.apply(store.list())


class CappedCursorMappingAdjuster(Protocol):
    """One step of the capped cursor mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCursorMapping, value: float) -> float: ...


@dataclass
class RoundingCappedCursorMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedCursorMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleCappedCursorMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CappedCursorMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedCursorMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedCursorMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedCursorMappingEngine:
    """Runs the capped cursor mapping steps in order and keeps a trace of each."""

    steps: list[CappedCursorMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedCursorMapping) -> float:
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

    def evaluate_all(self, items: list[CappedCursorMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_cursor_mapping_engine() -> CappedCursorMappingEngine:
    return CappedCursorMappingEngine(
        steps=[RoundingCappedCursorMappingAdjuster(step=0.25), LocaleCappedCursorMappingAdjuster(factors={"east": 1.39}), TieredCappedCursorMappingAdjuster(bounds=[1233.0, 1453.0, 6161.0], rates=[0.92, 1.09, 1.15])],
        trace=[],
        floor=2.6,
        ceiling=97985.3,
    )


@dataclass
class CappedCursorMappingView:
    """How screens and exports show a capped cursor mapping."""

    code_text: str
    title: str
    bytes_scanned_text: str
    label: str
    column: str
    locale: str
    weight_text: str
    ratio: str
    archived: str
    status_label: str


def to_capped_cursor_mapping_view(item: CappedCursorMapping) -> CappedCursorMappingView:
    return CappedCursorMappingView(
        code_text=item.code,
        title=item.title,
        bytes_scanned_text=str(item.bytes_scanned),
        label=truncate(item.label, 80),
        column=item.column,
        locale=item.locale,
        weight_text=format(item.weight, ".2f"),
        ratio=format(item.ratio, ".2f"),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_capped_cursor_mapping_views(items: list[CappedCursorMapping]) -> list[CappedCursorMappingView]:
    views: list[CappedCursorMappingView] = []
    for item in items:
        views.append(to_capped_cursor_mapping_view(item))
    return views


def sum_capped_cursor_mapping_view(view: CappedCursorMappingView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_weight = float(view.weight_text)
    parsed_ratio = float(view.ratio)
    return float(parsed_bytes_scanned) + parsed_weight + parsed_ratio


@dataclass
class CappedCursorMappingService:
    """Moves capped cursor mappings through their life cycle and keeps a journal of what it did."""

    store: CappedCursorMappingStore
    validator: CappedCursorMappingValidator
    clock: Clock
    journal: list[str]
    engine: CappedCursorMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cursor mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedCursorMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cursor mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedCursorMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cursor mapping {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_capped_cursor_mapping_service(store: CappedCursorMappingStore, clock: Clock) -> CappedCursorMappingService:
    return CappedCursorMappingService(
        store=store,
        validator=default_capped_cursor_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_cursor_mapping_engine(),
    )


def merge_capped_cursor_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_cursor_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_capped_cursor_mapping(score: float) -> str:
    """Names the band a capped cursor mapping score falls in."""
    if score < 36.3:
        return "minimal"
    if score < 46.0:
        return "watch"
    if score < 79.7:
        return "low"
    if score < 80.5:
        return "critical"
    return "elevated"
