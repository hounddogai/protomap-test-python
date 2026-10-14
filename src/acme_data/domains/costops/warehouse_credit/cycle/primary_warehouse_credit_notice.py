"""Primary warehouse credit notices: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.budget.warehouse_credit_budget import (
    WarehouseCreditBudget,
    classify_warehouse_credit_budget,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryWarehouseCreditNoticeStatus(StrEnum):
    """Where a primary warehouse credit notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryWarehouseCreditNotice:
    """A primary warehouse credit notice. Its code is unique within a tenant."""

    code: str
    title: str
    row_count: int
    checksum: str
    dataset_id: str
    status: PrimaryWarehouseCreditNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryWarehouseCreditNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryWarehouseCreditNoticeStatus) -> bool:
        match self.status:
            case PrimaryWarehouseCreditNoticeStatus.REQUESTED:
                return next_ == PrimaryWarehouseCreditNoticeStatus.EXPIRED
            case PrimaryWarehouseCreditNoticeStatus.GRANTED:
                match next_:
                    case PrimaryWarehouseCreditNoticeStatus.REVOKED:
                        return True
                return False
            case PrimaryWarehouseCreditNoticeStatus.REVOKED:
                return next_ == PrimaryWarehouseCreditNoticeStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryWarehouseCreditNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary warehouse credit notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> PrimaryWarehouseCreditNotice:
        return PrimaryWarehouseCreditNotice(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            checksum=self.checksum,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_warehouse_credit_notice(code: str, title: str) -> PrimaryWarehouseCreditNotice:
    """Starts a primary warehouse credit notice in status requested."""
    return PrimaryWarehouseCreditNotice(
        code=code,
        title=title,
        row_count=0,
        checksum="",
        dataset_id="",
        status=PrimaryWarehouseCreditNoticeStatus.REQUESTED,
    )


class PrimaryWarehouseCreditNoticeRule(Protocol):
    """A rule a primary warehouse credit notice must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryWarehouseCreditNotice) -> list[str]: ...


@dataclass
class PrimaryWarehouseCreditNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryWarehouseCreditNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class PrimaryWarehouseCreditNoticeRequiredCodeRule:
    message: str

    def check(self, item: PrimaryWarehouseCreditNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryWarehouseCreditNoticeChecksumLengthRule:
    max_length: int

    def check(self, item: PrimaryWarehouseCreditNotice) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryWarehouseCreditNoticeTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryWarehouseCreditNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryWarehouseCreditNoticeCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryWarehouseCreditNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryWarehouseCreditNoticeValidator:
    """Runs every rule of a primary warehouse credit notice."""

    rules: list[PrimaryWarehouseCreditNoticeRule]

    def validate(self, item: PrimaryWarehouseCreditNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryWarehouseCreditNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryWarehouseCreditNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_warehouse_credit_notice_validator() -> PrimaryWarehouseCreditNoticeValidator:
    return PrimaryWarehouseCreditNoticeValidator(
        rules=[PrimaryWarehouseCreditNoticeAllowedCodeRule(allowed=["weighted", "batched", "global"]), PrimaryWarehouseCreditNoticeRequiredCodeRule(message="primary warehouse credit notice needs a value"), PrimaryWarehouseCreditNoticeChecksumLengthRule(max_length=1000), PrimaryWarehouseCreditNoticeTitleLengthRule(max_length=32), PrimaryWarehouseCreditNoticeCodePrefixRule(prefix="X")],
    )


class PrimaryWarehouseCreditNoticeStore(Protocol):
    """Keeps primary warehouse credit notices by code."""

    def find(self, code: str) -> PrimaryWarehouseCreditNotice | None: ...

    def save(self, item: PrimaryWarehouseCreditNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryWarehouseCreditNotice]: ...


@dataclass
class MemoryPrimaryWarehouseCreditNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryWarehouseCreditNotice]
    order: list[str]

    def find(self, code: str) -> PrimaryWarehouseCreditNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryWarehouseCreditNotice) -> None:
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

    def list(self) -> list[PrimaryWarehouseCreditNotice]:
        out: list[PrimaryWarehouseCreditNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_warehouse_credit_notice_store() -> PrimaryWarehouseCreditNoticeStore:
    return MemoryPrimaryWarehouseCreditNoticeStore(items={}, order=[])


@dataclass
class CachedPrimaryWarehouseCreditNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryWarehouseCreditNoticeStore
    entries: dict[str, PrimaryWarehouseCreditNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryWarehouseCreditNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryWarehouseCreditNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryWarehouseCreditNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryWarehouseCreditNotice]:
        return self.inner.list()


def new_cached_primary_warehouse_credit_notice_store(
    inner: MemoryPrimaryWarehouseCreditNoticeStore,
    ttl: int,
    clock: Clock,
) -> PrimaryWarehouseCreditNoticeStore:
    return CachedPrimaryWarehouseCreditNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryWarehouseCreditNoticeQuery:
    """Selects primary warehouse credit notices. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryWarehouseCreditNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryWarehouseCreditNotice]) -> list[PrimaryWarehouseCreditNotice]:
        matched: list[PrimaryWarehouseCreditNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_warehouse_credit_notices(
    store: PrimaryWarehouseCreditNoticeStore,
    query: PrimaryWarehouseCreditNoticeQuery,
) -> list[PrimaryWarehouseCreditNotice]:
    return query.apply(store.list())


@dataclass
class PrimaryWarehouseCreditNoticeReport:
    """Totals of primary warehouse credit notices by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_primary_warehouse_credit_notice_report(
    title: str,
    items: list[PrimaryWarehouseCreditNotice],
    clock: Clock,
) -> PrimaryWarehouseCreditNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryWarehouseCreditNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryWarehouseCreditNoticeService:
    """Moves primary warehouse credit notices through their life cycle and keeps a journal of what it did."""

    store: PrimaryWarehouseCreditNoticeStore
    validator: PrimaryWarehouseCreditNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryWarehouseCreditNoticeStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryWarehouseCreditNoticeStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_primary_warehouse_credit_notice_service(
    store: PrimaryWarehouseCreditNoticeStore,
    clock: Clock,
) -> PrimaryWarehouseCreditNoticeService:
    return PrimaryWarehouseCreditNoticeService(
        store=store,
        validator=default_primary_warehouse_credit_notice_validator(),
        clock=clock,
        journal=[],
    )


def primary_warehouse_credit_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_warehouse_credit_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_primary_warehouse_credit_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_warehouse_credit_budgets_for_notice(items: list[WarehouseCreditBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_primary_warehouse_credit_notices_from_budget(
    items: list[WarehouseCreditBudget],
) -> list[PrimaryWarehouseCreditNotice]:
    out: list[PrimaryWarehouseCreditNotice] = []
    for item in items:
        derived = new_primary_warehouse_credit_notice(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_primary_warehouse_credit_notice(item: PrimaryWarehouseCreditNotice) -> str:
    return classify_warehouse_credit_budget(item.measured_value())
