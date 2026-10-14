"""Capped glossary term batches: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.primary_steward_allocation.lenient_steward_target import (
    lenient_steward_target_weight,
)
from acme_data.domains.catalogops.steward.primary_steward_allocation.primary_steward_target import (
    PrimaryStewardTarget,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class CappedGlossaryTermBatchStatus(StrEnum):
    """Where a capped glossary term batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedGlossaryTermBatch:
    """One capped glossary term batch, with what the planners need to act on it."""

    code: str
    title: str
    retries: int
    window_days: int
    visible: bool
    score: float
    bytes_scanned: int
    status: CappedGlossaryTermBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedGlossaryTermBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedGlossaryTermBatchStatus) -> bool:
        match self.status:
            case CappedGlossaryTermBatchStatus.DRAFT:
                return next_ == CappedGlossaryTermBatchStatus.ACTIVE
            case CappedGlossaryTermBatchStatus.PENDING:
                return next_ == CappedGlossaryTermBatchStatus.SUSPENDED
            case CappedGlossaryTermBatchStatus.ACTIVE:
                return next_ == CappedGlossaryTermBatchStatus.SUSPENDED or next_ == CappedGlossaryTermBatchStatus.CLOSED
            case CappedGlossaryTermBatchStatus.SUSPENDED:
                match next_:
                    case CappedGlossaryTermBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedGlossaryTermBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped glossary term batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped glossary term batch'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.window_days) * float(self.bytes_scanned), 2)

    def copy(self) -> CappedGlossaryTermBatch:
        return CappedGlossaryTermBatch(
            code=self.code,
            title=self.title,
            retries=self.retries,
            window_days=self.window_days,
            visible=self.visible,
            score=self.score,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_glossary_term_batch(code: str, title: str) -> CappedGlossaryTermBatch:
    """Starts a capped glossary term batch in status draft."""
    return CappedGlossaryTermBatch(
        code=code,
        title=title,
        retries=0,
        window_days=0,
        visible=False,
        score=0.0,
        bytes_scanned=0,
        status=CappedGlossaryTermBatchStatus.DRAFT,
    )


class CappedGlossaryTermBatchRule(Protocol):
    """A rule a capped glossary term batch must pass. Check returns its problems, or none."""

    def check(self, item: CappedGlossaryTermBatch) -> list[str]: ...


@dataclass
class CappedGlossaryTermBatchRetriesRangeRule:
    min: int
    max: int

    def check(self, item: CappedGlossaryTermBatch) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedGlossaryTermBatchRequiredTitleRule:
    message: str

    def check(self, item: CappedGlossaryTermBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedGlossaryTermBatchTitleLengthRule:
    max_length: int

    def check(self, item: CappedGlossaryTermBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedGlossaryTermBatchCodeLengthRule:
    max_length: int

    def check(self, item: CappedGlossaryTermBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedGlossaryTermBatchValidator:
    """Runs every rule of a capped glossary term batch."""

    rules: list[CappedGlossaryTermBatchRule]

    def validate(self, item: CappedGlossaryTermBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedGlossaryTermBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedGlossaryTermBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_glossary_term_batch_validator() -> CappedGlossaryTermBatchValidator:
    return CappedGlossaryTermBatchValidator(
        rules=[CappedGlossaryTermBatchRetriesRangeRule(min=80, max=255), CappedGlossaryTermBatchRequiredTitleRule(message="capped glossary term batch needs this field"), CappedGlossaryTermBatchTitleLengthRule(max_length=120), CappedGlossaryTermBatchCodeLengthRule(max_length=1000)],
    )


class CappedGlossaryTermBatchStore(Protocol):
    """Keeps capped glossary term batches by code."""

    def find(self, code: str) -> CappedGlossaryTermBatch | None: ...

    def save(self, item: CappedGlossaryTermBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedGlossaryTermBatch]: ...


@dataclass
class MemoryCappedGlossaryTermBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedGlossaryTermBatch]
    order: list[str]

    def find(self, code: str) -> CappedGlossaryTermBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedGlossaryTermBatch) -> None:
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

    def list(self) -> list[CappedGlossaryTermBatch]:
        out: list[CappedGlossaryTermBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_glossary_term_batch_store() -> CappedGlossaryTermBatchStore:
    return MemoryCappedGlossaryTermBatchStore(items={}, order=[])


@dataclass
class CachedCappedGlossaryTermBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedGlossaryTermBatchStore
    entries: dict[str, CappedGlossaryTermBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedGlossaryTermBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedGlossaryTermBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedGlossaryTermBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedGlossaryTermBatch]:
        return self.inner.list()


def new_cached_capped_glossary_term_batch_store(
    inner: MemoryCappedGlossaryTermBatchStore,
    ttl: int,
    clock: Clock,
) -> CappedGlossaryTermBatchStore:
    return CachedCappedGlossaryTermBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedGlossaryTermBatchQuery:
    """Selects capped glossary term batches. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedGlossaryTermBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedGlossaryTermBatch]) -> list[CappedGlossaryTermBatch]:
        matched: list[CappedGlossaryTermBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_glossary_term_batches(
    store: CappedGlossaryTermBatchStore,
    query: CappedGlossaryTermBatchQuery,
) -> list[CappedGlossaryTermBatch]:
    return query.apply(store.list())


class CappedGlossaryTermBatchModifier(Protocol):
    """One step of the capped glossary term batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedGlossaryTermBatch, value: float) -> float: ...


@dataclass
class CappedGlossaryTermBatchBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: CappedGlossaryTermBatch, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class RoundingCappedGlossaryTermBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedGlossaryTermBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedGlossaryTermBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedGlossaryTermBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedGlossaryTermBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedGlossaryTermBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedGlossaryTermBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedGlossaryTermBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedGlossaryTermBatchEngine:
    """Runs the capped glossary term batch steps in order and keeps a trace of each."""

    steps: list[CappedGlossaryTermBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedGlossaryTermBatch) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedGlossaryTermBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_glossary_term_batch_engine(flags: Registry) -> CappedGlossaryTermBatchEngine:
    return CappedGlossaryTermBatchEngine(
        steps=[CappedGlossaryTermBatchBytesScannedOffsetAdjuster(weight=1.74), RoundingCappedGlossaryTermBatchAdjuster(step=0.5), FlaggedCappedGlossaryTermBatchAdjuster(flags=flags, flag="capped-glossary-term-batch-default", percent=-1.5), TieredCappedGlossaryTermBatchAdjuster(bounds=[222.0, 2559.0, 6010.0], rates=[1.16, 1.07, 0.96]), MinimumCappedGlossaryTermBatchAdjuster(minimum=44.5)],
        trace=[],
        floor=2.6,
        ceiling=36843.3,
    )


@dataclass
class CappedGlossaryTermBatchView:
    """How screens and exports show a capped glossary term batch."""

    code: str
    title: str
    retries: str
    window_days_text: str
    visible_text: str
    score: str
    bytes_scanned: str
    status_label: str


def to_capped_glossary_term_batch_view(item: CappedGlossaryTermBatch) -> CappedGlossaryTermBatchView:
    return CappedGlossaryTermBatchView(
        code=truncate(item.code, 64),
        title=item.title,
        retries=str(item.retries),
        window_days_text=str(item.window_days),
        visible_text=f"{item.visible}",
        score=format(item.score, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_capped_glossary_term_batch_views(items: list[CappedGlossaryTermBatch]) -> list[CappedGlossaryTermBatchView]:
    views: list[CappedGlossaryTermBatchView] = []
    for item in items:
        views.append(to_capped_glossary_term_batch_view(item))
    return views


def sum_capped_glossary_term_batch_view(view: CappedGlossaryTermBatchView) -> float:
    parsed_retries = int(view.retries)
    parsed_window_days = int(view.window_days_text)
    parsed_score = float(view.score)
    return float(parsed_retries) + float(parsed_window_days) + parsed_score


@dataclass
class CappedGlossaryTermBatchDesk:
    """Moves capped glossary term batches through their life cycle and keeps a journal of what it did."""

    store: CappedGlossaryTermBatchStore
    validator: CappedGlossaryTermBatchValidator
    clock: Clock
    journal: list[str]
    engine: CappedGlossaryTermBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped glossary term batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedGlossaryTermBatchStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped glossary term batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedGlossaryTermBatchStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped glossary term batch {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_capped_glossary_term_batch_desk(
    store: CappedGlossaryTermBatchStore,
    clock: Clock,
    flags: Registry,
) -> CappedGlossaryTermBatchDesk:
    return CappedGlossaryTermBatchDesk(
        store=store,
        validator=default_capped_glossary_term_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_glossary_term_batch_engine(flags),
    )


def merge_capped_glossary_term_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_capped_glossary_term_batch(score: float) -> str:
    """Names the band a capped glossary term batch score falls in."""
    if score < 23.6:
        return "watch"
    if score < 42.4:
        return "low"
    if score < 77.1:
        return "elevated"
    if score < 82.8:
        return "minimal"
    return "critical"


def summarize_primary_steward_targets_for_batch(items: list[PrimaryStewardTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_glossary_term_batches_from_target(
    items: list[PrimaryStewardTarget],
) -> list[CappedGlossaryTermBatch]:
    out: list[CappedGlossaryTermBatch] = []
    for item in items:
        derived = new_capped_glossary_term_batch(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_capped_glossary_term_batch(item: CappedGlossaryTermBatch) -> float:
    return lenient_steward_target_weight(9, True)
