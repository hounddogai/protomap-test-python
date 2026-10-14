"""Lenient variant batches: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.mapping.seasonal_guardrail_template import (
    SeasonalGuardrailTemplate,
    classify_seasonal_guardrail_template,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientVariantBatchStatus(StrEnum):
    """Where a lenient variant batch is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientVariantBatch:
    """One lenient variant batch, with what the planners need to act on it."""

    code: str
    name: str
    quantity: int
    created_at: int
    margin: float
    locale: str
    status: LenientVariantBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientVariantBatchStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientVariantBatchStatus) -> bool:
        match self.status:
            case LenientVariantBatchStatus.NEW:
                return next_ == LenientVariantBatchStatus.FAILED
            case LenientVariantBatchStatus.QUEUED:
                match next_:
                    case LenientVariantBatchStatus.FAILED:
                        return True
                return False
            case LenientVariantBatchStatus.RUNNING:
                match next_:
                    case LenientVariantBatchStatus.DONE:
                        return True
                return False
            case LenientVariantBatchStatus.DONE:
                match next_:
                    case LenientVariantBatchStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientVariantBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient variant batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_volume(self) -> float:
        return round(float(self.quantity) - self.margin, 2)

    def copy(self) -> LenientVariantBatch:
        return LenientVariantBatch(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            created_at=self.created_at,
            margin=self.margin,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_variant_batch(code: str, name: str) -> LenientVariantBatch:
    """Starts a lenient variant batch in status new."""
    return LenientVariantBatch(
        code=code,
        name=name,
        quantity=0,
        created_at=0,
        margin=0.0,
        locale="",
        status=LenientVariantBatchStatus.NEW,
    )


class LenientVariantBatchRule(Protocol):
    """A rule a lenient variant batch must pass. Check returns its problems, or none."""

    def check(self, item: LenientVariantBatch) -> list[str]: ...


@dataclass
class LenientVariantBatchCodeLengthRule:
    max_length: int

    def check(self, item: LenientVariantBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientVariantBatchMarginRangeRule:
    min: float
    max: float

    def check(self, item: LenientVariantBatch) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientVariantBatchQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LenientVariantBatch) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class LenientVariantBatchLocaleLengthRule:
    max_length: int

    def check(self, item: LenientVariantBatch) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientVariantBatchRequiredLocaleRule:
    message: str

    def check(self, item: LenientVariantBatch) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientVariantBatchValidator:
    """Runs every rule of a lenient variant batch."""

    rules: list[LenientVariantBatchRule]

    def validate(self, item: LenientVariantBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientVariantBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientVariantBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_variant_batch_validator() -> LenientVariantBatchValidator:
    return LenientVariantBatchValidator(
        rules=[LenientVariantBatchCodeLengthRule(max_length=255), LenientVariantBatchMarginRangeRule(min=9.8, max=1205.6), LenientVariantBatchQuantityRangeRule(min=32, max=86400), LenientVariantBatchLocaleLengthRule(max_length=86400), LenientVariantBatchRequiredLocaleRule(message="lenient variant batch needs an entry")],
    )


class LenientVariantBatchStore(Protocol):
    """Keeps lenient variant batches by code."""

    def find(self, code: str) -> LenientVariantBatch | None: ...

    def save(self, item: LenientVariantBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientVariantBatch]: ...


@dataclass
class MemoryLenientVariantBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientVariantBatch]
    order: list[str]

    def find(self, code: str) -> LenientVariantBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientVariantBatch) -> None:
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

    def list(self) -> list[LenientVariantBatch]:
        out: list[LenientVariantBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_variant_batch_store() -> LenientVariantBatchStore:
    return MemoryLenientVariantBatchStore(items={}, order=[])


@dataclass
class CachedLenientVariantBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientVariantBatchStore
    entries: dict[str, LenientVariantBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientVariantBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientVariantBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientVariantBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientVariantBatch]:
        return self.inner.list()


def new_cached_lenient_variant_batch_store(
    inner: MemoryLenientVariantBatchStore,
    ttl: int,
    clock: Clock,
) -> LenientVariantBatchStore:
    return CachedLenientVariantBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientVariantBatchQuery:
    """Selects lenient variant batches. Empty fields match all."""

    locale: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientVariantBatch) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientVariantBatch]) -> list[LenientVariantBatch]:
        matched: list[LenientVariantBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_variant_batches(
    store: LenientVariantBatchStore,
    query: LenientVariantBatchQuery,
) -> list[LenientVariantBatch]:
    return query.apply(store.list())


@dataclass
class LenientVariantBatchReport:
    """Totals of lenient variant batches by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_lenient_variant_batch_report(
    title: str,
    items: list[LenientVariantBatch],
    clock: Clock,
) -> LenientVariantBatchReport:
    groups: dict[str, list[LenientVariantBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientVariantBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return LenientVariantBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientVariantBatchDesk:
    """Moves lenient variant batches through their life cycle and keeps a journal of what it did."""

    store: LenientVariantBatchStore
    validator: LenientVariantBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient variant batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientVariantBatchStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient variant batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientVariantBatchStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_lenient_variant_batch_desk(store: LenientVariantBatchStore, clock: Clock) -> LenientVariantBatchDesk:
    return LenientVariantBatchDesk(
        store=store,
        validator=default_lenient_variant_batch_validator(),
        clock=clock,
        journal=[],
    )


def lenient_variant_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_lenient_variant_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_lenient_variant_batch_code(code: str) -> str:
    """Puts a lenient variant batch code in its canonical LVB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LVB-"):
        return clean
    return f"LVB-{clean.replace(' ', '-')}"


def summarize_seasonal_guardrail_templates_for_batch(items: list[SeasonalGuardrailTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_lenient_variant_batches_from_template(
    items: list[SeasonalGuardrailTemplate],
) -> list[LenientVariantBatch]:
    out: list[LenientVariantBatch] = []
    for item in items:
        derived = new_lenient_variant_batch(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_lenient_variant_batch(item: LenientVariantBatch) -> str:
    return classify_seasonal_guardrail_template(item.adjusted_volume())
