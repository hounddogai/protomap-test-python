"""Tiered dimension targets: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.template.batched_dimension_template import (
    classify_batched_dimension_template,
)
from acme_data.domains.semantic.dimension.template.default_dimension_checkpoint import DefaultDimensionCheckpoint
from acme_data.domains.semantic.query_plan.variance.query_plan_proposal import QueryPlanProposal
from acme_data.domains.semantic.query_plan.variance.tiered_query_plan_ledger import (
    normalize_tiered_query_plan_ledger_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredDimensionTargetStatus(StrEnum):
    """Where a tiered dimension target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredDimensionTarget:
    """A tiered dimension target as the dimension team keeps it."""

    code: str
    title: str
    score: float
    channel: str
    null_ratio: float
    phone: str
    external_ref: str
    updated_at: int
    partition: str
    batch_size: int
    source: str
    status: TieredDimensionTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDimensionTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredDimensionTargetStatus) -> bool:
        match self.status:
            case TieredDimensionTargetStatus.PROPOSED:
                match next_:
                    case TieredDimensionTargetStatus.REJECTED | TieredDimensionTargetStatus.WITHDRAWN:
                        return True
                return False
            case TieredDimensionTargetStatus.APPROVED:
                match next_:
                    case TieredDimensionTargetStatus.REJECTED | TieredDimensionTargetStatus.WITHDRAWN:
                        return True
                return False
            case TieredDimensionTargetStatus.REJECTED:
                return next_ == TieredDimensionTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredDimensionTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered dimension target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered dimension target'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.batch_size) * self.score, 2)

    def copy(self) -> TieredDimensionTarget:
        return TieredDimensionTarget(
            code=self.code,
            title=self.title,
            score=self.score,
            channel=self.channel,
            null_ratio=self.null_ratio,
            phone=self.phone,
            external_ref=self.external_ref,
            updated_at=self.updated_at,
            partition=self.partition,
            batch_size=self.batch_size,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tiered_dimension_target(code: str, title: str) -> TieredDimensionTarget:
    """Starts a tiered dimension target in status proposed."""
    return TieredDimensionTarget(
        code=code,
        title=title,
        score=0.0,
        channel="",
        null_ratio=0.0,
        phone="",
        external_ref="",
        updated_at=0,
        partition="",
        batch_size=0,
        source="",
        status=TieredDimensionTargetStatus.PROPOSED,
    )


class TieredDimensionTargetRule(Protocol):
    """A rule a tiered dimension target must pass. Check returns its problems, or none."""

    def check(self, item: TieredDimensionTarget) -> list[str]: ...


@dataclass
class TieredDimensionTargetRequiredPhoneRule:
    message: str

    def check(self, item: TieredDimensionTarget) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDimensionTargetCodeLengthRule:
    max_length: int

    def check(self, item: TieredDimensionTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDimensionTargetPhoneLengthRule:
    max_length: int

    def check(self, item: TieredDimensionTarget) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDimensionTargetTitleLengthRule:
    max_length: int

    def check(self, item: TieredDimensionTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDimensionTargetChannelLengthRule:
    max_length: int

    def check(self, item: TieredDimensionTarget) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDimensionTargetValidator:
    """Runs every rule of a tiered dimension target."""

    rules: list[TieredDimensionTargetRule]

    def validate(self, item: TieredDimensionTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredDimensionTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDimensionTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_dimension_target_validator() -> TieredDimensionTargetValidator:
    return TieredDimensionTargetValidator(
        rules=[TieredDimensionTargetRequiredPhoneRule(message="tiered dimension target needs this field"), TieredDimensionTargetCodeLengthRule(max_length=32), TieredDimensionTargetPhoneLengthRule(max_length=3600), TieredDimensionTargetTitleLengthRule(max_length=64), TieredDimensionTargetChannelLengthRule(max_length=255)],
    )


class TieredDimensionTargetStore(Protocol):
    """Keeps tiered dimension targets by code."""

    def find(self, code: str) -> TieredDimensionTarget | None: ...

    def save(self, item: TieredDimensionTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredDimensionTarget]: ...


@dataclass
class MemoryTieredDimensionTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredDimensionTarget]
    order: list[str]

    def find(self, code: str) -> TieredDimensionTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredDimensionTarget) -> None:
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

    def list(self) -> list[TieredDimensionTarget]:
        out: list[TieredDimensionTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_dimension_target_store() -> TieredDimensionTargetStore:
    return MemoryTieredDimensionTargetStore(items={}, order=[])


@dataclass
class CachedTieredDimensionTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredDimensionTargetStore
    entries: dict[str, TieredDimensionTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredDimensionTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredDimensionTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredDimensionTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredDimensionTarget]:
        return self.inner.list()


def new_cached_tiered_dimension_target_store(
    inner: MemoryTieredDimensionTargetStore,
    ttl: int,
    clock: Clock,
) -> TieredDimensionTargetStore:
    return CachedTieredDimensionTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredDimensionTargetQuery:
    """Selects tiered dimension targets. Empty fields match all."""

    channel: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredDimensionTarget) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredDimensionTarget]) -> list[TieredDimensionTarget]:
        matched: list[TieredDimensionTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_dimension_targets(
    store: TieredDimensionTargetStore,
    query: TieredDimensionTargetQuery,
) -> list[TieredDimensionTarget]:
    return query.apply(store.list())


class TieredDimensionTargetFactor(Protocol):
    """One step of the tiered dimension target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredDimensionTarget, value: float) -> float: ...


@dataclass
class CapTieredDimensionTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredDimensionTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDimensionTargetUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: TieredDimensionTarget, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class MinimumTieredDimensionTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredDimensionTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDimensionTargetEngine:
    """Runs the tiered dimension target steps in order and keeps a trace of each."""

    steps: list[TieredDimensionTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredDimensionTarget) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[TieredDimensionTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_dimension_target_engine() -> TieredDimensionTargetEngine:
    return TieredDimensionTargetEngine(
        steps=[CapTieredDimensionTargetAdjuster(cap=16221.0), TieredDimensionTargetUpdatedAtOffsetAdjuster(weight=0.18), MinimumTieredDimensionTargetAdjuster(minimum=13.4)],
        trace=[],
        floor=3.3,
        ceiling=24770.6,
    )


@dataclass
class TieredDimensionTargetView:
    """How screens and exports show a tiered dimension target."""

    code: str
    title_text: str
    score: str
    channel: str
    null_ratio: str
    phone: str
    external_ref: str
    updated_at: str
    partition_text: str
    batch_size: str
    source: str
    status_label: str


def to_tiered_dimension_target_view(item: TieredDimensionTarget) -> TieredDimensionTargetView:
    return TieredDimensionTargetView(
        code=truncate(item.code, 40),
        title_text=item.title,
        score=format(item.score, ".2f"),
        channel=item.channel,
        null_ratio=format(item.null_ratio, ".2f"),
        phone=item.phone,
        external_ref=item.external_ref,
        updated_at=str(item.updated_at),
        partition_text=item.partition,
        batch_size=str(item.batch_size),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_dimension_target_views(items: list[TieredDimensionTarget]) -> list[TieredDimensionTargetView]:
    views: list[TieredDimensionTargetView] = []
    for item in items:
        views.append(to_tiered_dimension_target_view(item))
    return views


def sum_tiered_dimension_target_view(view: TieredDimensionTargetView) -> float:
    parsed_score = float(view.score)
    parsed_null_ratio = float(view.null_ratio)
    parsed_updated_at = int(view.updated_at)
    return parsed_score + parsed_null_ratio + float(parsed_updated_at)


@dataclass
class TieredDimensionTargetManager:
    """Moves tiered dimension targets through their life cycle and keeps a journal of what it did."""

    store: TieredDimensionTargetStore
    validator: TieredDimensionTargetValidator
    clock: Clock
    journal: list[str]
    engine: TieredDimensionTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered dimension target {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredDimensionTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered dimension target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredDimensionTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered dimension target {code} not found")
        result = self.engine.compute(item)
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


def new_tiered_dimension_target_manager(
    store: TieredDimensionTargetStore,
    clock: Clock,
) -> TieredDimensionTargetManager:
    return TieredDimensionTargetManager(
        store=store,
        validator=default_tiered_dimension_target_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_dimension_target_engine(),
    )


def tiered_dimension_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_tiered_dimension_target_code(code: str) -> str:
    """Puts a tiered dimension target code in its canonical TDT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TDT-"):
        return clean
    return f"TDT-{clean.replace(' ', '-')}"


def merge_tiered_dimension_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_dimension_checkpoints_for_target(items: list[DefaultDimensionCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_tiered_dimension_targets_from_checkpoint(
    items: list[DefaultDimensionCheckpoint],
) -> list[TieredDimensionTarget]:
    out: list[TieredDimensionTarget] = []
    for item in items:
        derived = new_tiered_dimension_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_tiered_dimension_target(item: TieredDimensionTarget) -> str:
    return classify_batched_dimension_template(item.weighted_exposure())


def summarize_query_plan_proposals_for_target(items: list[QueryPlanProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_tiered_dimension_targets_from_proposal(items: list[QueryPlanProposal]) -> list[TieredDimensionTarget]:
    out: list[TieredDimensionTarget] = []
    for item in items:
        derived = new_tiered_dimension_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_tiered_dimension_target(item: TieredDimensionTarget) -> str:
    return normalize_tiered_query_plan_ledger_code(item.code)
