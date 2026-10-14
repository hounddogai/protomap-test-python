"""Tiered access request items: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredAccessRequestItemStatus(StrEnum):
    """Where a tiered access request item is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredAccessRequestItem:
    """One tiered access request item, with what the planners need to act on it."""

    code: str
    label: str
    watermark: int
    external_ref: str
    category: str
    revision: int
    null_ratio: float
    status: TieredAccessRequestItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAccessRequestItemStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredAccessRequestItemStatus) -> bool:
        match self.status:
            case TieredAccessRequestItemStatus.NEW:
                match next_:
                    case TieredAccessRequestItemStatus.QUEUED | TieredAccessRequestItemStatus.RUNNING:
                        return True
                return False
            case TieredAccessRequestItemStatus.QUEUED:
                match next_:
                    case TieredAccessRequestItemStatus.DONE | TieredAccessRequestItemStatus.FAILED:
                        return True
                return False
            case TieredAccessRequestItemStatus.RUNNING:
                match next_:
                    case TieredAccessRequestItemStatus.FAILED:
                        return True
                return False
            case TieredAccessRequestItemStatus.DONE:
                return next_ == TieredAccessRequestItemStatus.FAILED
        return False

    def move_to(self, next_: TieredAccessRequestItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered access request item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'tiered access request item'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.watermark) * self.null_ratio, 2)

    def copy(self) -> TieredAccessRequestItem:
        return TieredAccessRequestItem(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            external_ref=self.external_ref,
            category=self.category,
            revision=self.revision,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_access_request_item(code: str, label: str) -> TieredAccessRequestItem:
    """Starts a tiered access request item in status new."""
    return TieredAccessRequestItem(
        code=code,
        label=label,
        watermark=0,
        external_ref="",
        category="",
        revision=0,
        null_ratio=0.0,
        status=TieredAccessRequestItemStatus.NEW,
    )


class TieredAccessRequestItemRule(Protocol):
    """A rule a tiered access request item must pass. Check returns its problems, or none."""

    def check(self, item: TieredAccessRequestItem) -> list[str]: ...


@dataclass
class TieredAccessRequestItemCodeLengthRule:
    max_length: int

    def check(self, item: TieredAccessRequestItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAccessRequestItemRequiredExternalRefRule:
    message: str

    def check(self, item: TieredAccessRequestItem) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAccessRequestItemLabelLengthRule:
    max_length: int

    def check(self, item: TieredAccessRequestItem) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAccessRequestItemCategoryLengthRule:
    max_length: int

    def check(self, item: TieredAccessRequestItem) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAccessRequestItemAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: TieredAccessRequestItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is unknown"]
        return []


@dataclass
class TieredAccessRequestItemRequiredCategoryRule:
    message: str

    def check(self, item: TieredAccessRequestItem) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAccessRequestItemValidator:
    """Runs every rule of a tiered access request item."""

    rules: list[TieredAccessRequestItemRule]

    def validate(self, item: TieredAccessRequestItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredAccessRequestItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredAccessRequestItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_access_request_item_validator() -> TieredAccessRequestItemValidator:
    return TieredAccessRequestItemValidator(
        rules=[TieredAccessRequestItemCodeLengthRule(max_length=3600), TieredAccessRequestItemRequiredExternalRefRule(message="tiered access request item needs an entry"), TieredAccessRequestItemLabelLengthRule(max_length=86400), TieredAccessRequestItemCategoryLengthRule(max_length=80), TieredAccessRequestItemAllowedCategoryRule(allowed=["seasonal"]), TieredAccessRequestItemRequiredCategoryRule(message="tiered access request item needs an entry")],
    )


class TieredAccessRequestItemStore(Protocol):
    """Keeps tiered access request items by code."""

    def find(self, code: str) -> TieredAccessRequestItem | None: ...

    def save(self, item: TieredAccessRequestItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredAccessRequestItem]: ...


@dataclass
class MemoryTieredAccessRequestItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredAccessRequestItem]
    order: list[str]

    def find(self, code: str) -> TieredAccessRequestItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredAccessRequestItem) -> None:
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

    def list(self) -> list[TieredAccessRequestItem]:
        out: list[TieredAccessRequestItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_access_request_item_store() -> TieredAccessRequestItemStore:
    return MemoryTieredAccessRequestItemStore(items={}, order=[])


@dataclass
class CachedTieredAccessRequestItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredAccessRequestItemStore
    entries: dict[str, TieredAccessRequestItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredAccessRequestItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredAccessRequestItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredAccessRequestItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredAccessRequestItem]:
        return self.inner.list()


def new_cached_tiered_access_request_item_store(
    inner: MemoryTieredAccessRequestItemStore,
    ttl: int,
    clock: Clock,
) -> TieredAccessRequestItemStore:
    return CachedTieredAccessRequestItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredAccessRequestItemQuery:
    """Selects tiered access request items. Empty fields match all."""

    category: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredAccessRequestItem) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredAccessRequestItem]) -> list[TieredAccessRequestItem]:
        matched: list[TieredAccessRequestItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_access_request_items(
    store: TieredAccessRequestItemStore,
    query: TieredAccessRequestItemQuery,
) -> list[TieredAccessRequestItem]:
    return query.apply(store.list())


@dataclass
class TieredAccessRequestItemReport:
    """Totals of tiered access request items by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_tiered_access_request_item_report(
    title: str,
    items: list[TieredAccessRequestItem],
    clock: Clock,
) -> TieredAccessRequestItemReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return TieredAccessRequestItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_tiered_access_request_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-access-request-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_access_request_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_tiered_access_request_item(score: float) -> str:
    """Names the band a tiered access request item score falls in."""
    if score < 17.2:
        return "ok"
    if score < 36.1:
        return "high"
    return "elevated"


def tiered_access_request_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
