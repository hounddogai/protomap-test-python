"""Fallback warehouse credit batches: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.reservation.chargeback_adjustment import (
    normalize_chargeback_adjustment_code,
)
from acme_data.domains.costops.chargeback.reservation.tiered_chargeback_template import TieredChargebackTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class FallbackWarehouseCreditBatchStatus(StrEnum):
    """Where a fallback warehouse credit batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackWarehouseCreditBatch:
    """A fallback warehouse credit batch. Its code is unique within a tenant."""

    code: str
    title: str
    segment: str
    feature_name: str
    revision: int
    owner_id: str
    expires_at: int
    null_ratio: float
    window_days: int
    floor_value: float
    status: FallbackWarehouseCreditBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackWarehouseCreditBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackWarehouseCreditBatchStatus) -> bool:
        match self.status:
            case FallbackWarehouseCreditBatchStatus.OPEN:
                match next_:
                    case FallbackWarehouseCreditBatchStatus.IN_REVIEW | FallbackWarehouseCreditBatchStatus.ARCHIVED:
                        return True
                return False
            case FallbackWarehouseCreditBatchStatus.IN_REVIEW:
                return next_ == FallbackWarehouseCreditBatchStatus.RESOLVED
            case FallbackWarehouseCreditBatchStatus.RESOLVED:
                return next_ == FallbackWarehouseCreditBatchStatus.REOPENED or next_ == FallbackWarehouseCreditBatchStatus.ARCHIVED
            case FallbackWarehouseCreditBatchStatus.REOPENED:
                return next_ == FallbackWarehouseCreditBatchStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackWarehouseCreditBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback warehouse credit batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'fallback warehouse credit batch'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.expires_at) - float(self.window_days), 2)

    def copy(self) -> FallbackWarehouseCreditBatch:
        return FallbackWarehouseCreditBatch(
            code=self.code,
            title=self.title,
            segment=self.segment,
            feature_name=self.feature_name,
            revision=self.revision,
            owner_id=self.owner_id,
            expires_at=self.expires_at,
            null_ratio=self.null_ratio,
            window_days=self.window_days,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_warehouse_credit_batch(code: str, title: str) -> FallbackWarehouseCreditBatch:
    """Starts a fallback warehouse credit batch in status open."""
    return FallbackWarehouseCreditBatch(
        code=code,
        title=title,
        segment="",
        feature_name="",
        revision=0,
        owner_id="",
        expires_at=0,
        null_ratio=0.0,
        window_days=0,
        floor_value=0.0,
        status=FallbackWarehouseCreditBatchStatus.OPEN,
    )


class FallbackWarehouseCreditBatchRule(Protocol):
    """A rule a fallback warehouse credit batch must pass. Check returns its problems, or none."""

    def check(self, item: FallbackWarehouseCreditBatch) -> list[str]: ...


@dataclass
class FallbackWarehouseCreditBatchSegmentLengthRule:
    max_length: int

    def check(self, item: FallbackWarehouseCreditBatch) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackWarehouseCreditBatchCodePrefixRule:
    prefix: str

    def check(self, item: FallbackWarehouseCreditBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackWarehouseCreditBatchExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackWarehouseCreditBatch) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackWarehouseCreditBatchCodeLengthRule:
    max_length: int

    def check(self, item: FallbackWarehouseCreditBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackWarehouseCreditBatchValidator:
    """Runs every rule of a fallback warehouse credit batch."""

    rules: list[FallbackWarehouseCreditBatchRule]

    def validate(self, item: FallbackWarehouseCreditBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackWarehouseCreditBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackWarehouseCreditBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_warehouse_credit_batch_validator() -> FallbackWarehouseCreditBatchValidator:
    return FallbackWarehouseCreditBatchValidator(
        rules=[FallbackWarehouseCreditBatchSegmentLengthRule(max_length=3600), FallbackWarehouseCreditBatchCodePrefixRule(prefix="REF"), FallbackWarehouseCreditBatchExpiresAtRangeRule(min=64, max=255), FallbackWarehouseCreditBatchCodeLengthRule(max_length=120)],
    )


class FallbackWarehouseCreditBatchStore(Protocol):
    """Keeps fallback warehouse credit batches by code."""

    def find(self, code: str) -> FallbackWarehouseCreditBatch | None: ...

    def save(self, item: FallbackWarehouseCreditBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackWarehouseCreditBatch]: ...


@dataclass
class MemoryFallbackWarehouseCreditBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackWarehouseCreditBatch]
    order: list[str]

    def find(self, code: str) -> FallbackWarehouseCreditBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackWarehouseCreditBatch) -> None:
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

    def list(self) -> list[FallbackWarehouseCreditBatch]:
        out: list[FallbackWarehouseCreditBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_warehouse_credit_batch_store() -> FallbackWarehouseCreditBatchStore:
    return MemoryFallbackWarehouseCreditBatchStore(items={}, order=[])


@dataclass
class CachedFallbackWarehouseCreditBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackWarehouseCreditBatchStore
    entries: dict[str, FallbackWarehouseCreditBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackWarehouseCreditBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackWarehouseCreditBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackWarehouseCreditBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackWarehouseCreditBatch]:
        return self.inner.list()


def new_cached_fallback_warehouse_credit_batch_store(
    inner: MemoryFallbackWarehouseCreditBatchStore,
    ttl: int,
    clock: Clock,
) -> FallbackWarehouseCreditBatchStore:
    return CachedFallbackWarehouseCreditBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackWarehouseCreditBatchQuery:
    """Selects fallback warehouse credit batches. Empty fields match all."""

    segment: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackWarehouseCreditBatch) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackWarehouseCreditBatch]) -> list[FallbackWarehouseCreditBatch]:
        matched: list[FallbackWarehouseCreditBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_warehouse_credit_batches(
    store: FallbackWarehouseCreditBatchStore,
    query: FallbackWarehouseCreditBatchQuery,
) -> list[FallbackWarehouseCreditBatch]:
    return query.apply(store.list())


class FallbackWarehouseCreditBatchFactor(Protocol):
    """One step of the fallback warehouse credit batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackWarehouseCreditBatch, value: float) -> float: ...


@dataclass
class FallbackWarehouseCreditBatchNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: FallbackWarehouseCreditBatch, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumFallbackWarehouseCreditBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackWarehouseCreditBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingFallbackWarehouseCreditBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackWarehouseCreditBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFallbackWarehouseCreditBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackWarehouseCreditBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackWarehouseCreditBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackWarehouseCreditBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackWarehouseCreditBatchEngine:
    """Runs the fallback warehouse credit batch steps in order and keeps a trace of each."""

    steps: list[FallbackWarehouseCreditBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackWarehouseCreditBatch) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackWarehouseCreditBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_warehouse_credit_batch_engine(flags: Registry) -> FallbackWarehouseCreditBatchEngine:
    return FallbackWarehouseCreditBatchEngine(
        steps=[FallbackWarehouseCreditBatchNullRatioOffsetAdjuster(weight=0.23), MinimumFallbackWarehouseCreditBatchAdjuster(minimum=47.8), RoundingFallbackWarehouseCreditBatchAdjuster(step=1.0), FlaggedFallbackWarehouseCreditBatchAdjuster(flags=flags, flag="fallback-warehouse-credit-batch-tiered", percent=-2.7), CapFallbackWarehouseCreditBatchAdjuster(cap=17936.0)],
        trace=[],
        floor=3.4,
        ceiling=73407.4,
    )


@dataclass
class FallbackWarehouseCreditBatchView:
    """How screens and exports show a fallback warehouse credit batch."""

    code: str
    title: str
    segment: str
    feature_name_text: str
    revision_text: str
    owner_id_text: str
    expires_at: str
    null_ratio_text: str
    window_days: str
    floor_value: str
    status_label: str


def to_fallback_warehouse_credit_batch_view(item: FallbackWarehouseCreditBatch) -> FallbackWarehouseCreditBatchView:
    return FallbackWarehouseCreditBatchView(
        code=item.code,
        title=truncate(item.title, 80),
        segment=truncate(item.segment, 120),
        feature_name_text=truncate(item.feature_name, 40),
        revision_text=str(item.revision),
        owner_id_text=item.owner_id,
        expires_at=str(item.expires_at),
        null_ratio_text=format(item.null_ratio, ".2f"),
        window_days=str(item.window_days),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_warehouse_credit_batch_views(
    items: list[FallbackWarehouseCreditBatch],
) -> list[FallbackWarehouseCreditBatchView]:
    views: list[FallbackWarehouseCreditBatchView] = []
    for item in items:
        views.append(to_fallback_warehouse_credit_batch_view(item))
    return views


def sum_fallback_warehouse_credit_batch_view(view: FallbackWarehouseCreditBatchView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_expires_at = int(view.expires_at)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_revision) + float(parsed_expires_at) + parsed_null_ratio


@dataclass
class FallbackWarehouseCreditBatchCoordinator:
    """Moves fallback warehouse credit batches through their life cycle and keeps a journal of what it did."""

    store: FallbackWarehouseCreditBatchStore
    validator: FallbackWarehouseCreditBatchValidator
    clock: Clock
    journal: list[str]
    engine: FallbackWarehouseCreditBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback warehouse credit batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackWarehouseCreditBatchStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback warehouse credit batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackWarehouseCreditBatchStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback warehouse credit batch {code} not found")
        result = self.engine.run(item)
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


def new_fallback_warehouse_credit_batch_coordinator(
    store: FallbackWarehouseCreditBatchStore,
    clock: Clock,
    flags: Registry,
) -> FallbackWarehouseCreditBatchCoordinator:
    return FallbackWarehouseCreditBatchCoordinator(
        store=store,
        validator=default_fallback_warehouse_credit_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_warehouse_credit_batch_engine(flags),
    )


def normalize_fallback_warehouse_credit_batch_code(code: str) -> str:
    """Puts a fallback warehouse credit batch code in its canonical FWCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FWCB-"):
        return clean
    return f"FWCB-{clean.replace(' ', '-')}"


def fallback_warehouse_credit_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_warehouse_credit_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def fallback_warehouse_credit_batch_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_tiered_chargeback_templates_for_batch(items: list[TieredChargebackTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_fallback_warehouse_credit_batches_from_template(
    items: list[TieredChargebackTemplate],
) -> list[FallbackWarehouseCreditBatch]:
    out: list[FallbackWarehouseCreditBatch] = []
    for item in items:
        derived = new_fallback_warehouse_credit_batch(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_fallback_warehouse_credit_batch(item: FallbackWarehouseCreditBatch) -> str:
    return normalize_chargeback_adjustment_code(item.code)
