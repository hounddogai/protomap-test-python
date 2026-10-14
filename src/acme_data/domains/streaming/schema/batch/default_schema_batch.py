"""Default schema batches: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultSchemaBatchStatus(StrEnum):
    """Where a default schema batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultSchemaBatch:
    """A default schema batch as the schema team keeps it."""

    code: str
    name: str
    amount: float
    unit: str
    score: float
    status: DefaultSchemaBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSchemaBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultSchemaBatchStatus) -> bool:
        match self.status:
            case DefaultSchemaBatchStatus.PROPOSED:
                match next_:
                    case DefaultSchemaBatchStatus.APPROVED | DefaultSchemaBatchStatus.REJECTED:
                        return True
                return False
            case DefaultSchemaBatchStatus.APPROVED:
                return next_ == DefaultSchemaBatchStatus.REJECTED or next_ == DefaultSchemaBatchStatus.WITHDRAWN
            case DefaultSchemaBatchStatus.REJECTED:
                match next_:
                    case DefaultSchemaBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultSchemaBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default schema batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default schema batch'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.score * self.amount, 2)

    def copy(self) -> DefaultSchemaBatch:
        return DefaultSchemaBatch(
            code=self.code,
            name=self.name,
            amount=self.amount,
            unit=self.unit,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_default_schema_batch(code: str, name: str) -> DefaultSchemaBatch:
    """Starts a default schema batch in status proposed."""
    return DefaultSchemaBatch(
        code=code,
        name=name,
        amount=0.0,
        unit="",
        score=0.0,
        status=DefaultSchemaBatchStatus.PROPOSED,
    )


class DefaultSchemaBatchRule(Protocol):
    """A rule a default schema batch must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSchemaBatch) -> list[str]: ...


@dataclass
class DefaultSchemaBatchCodePrefixRule:
    prefix: str

    def check(self, item: DefaultSchemaBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultSchemaBatchRequiredCodeRule:
    message: str

    def check(self, item: DefaultSchemaBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultSchemaBatchAmountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultSchemaBatch) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultSchemaBatchValidator:
    """Runs every rule of a default schema batch."""

    rules: list[DefaultSchemaBatchRule]

    def validate(self, item: DefaultSchemaBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultSchemaBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSchemaBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_schema_batch_validator() -> DefaultSchemaBatchValidator:
    return DefaultSchemaBatchValidator(
        rules=[DefaultSchemaBatchCodePrefixRule(prefix="ACM"), DefaultSchemaBatchRequiredCodeRule(message="default schema batch needs a value"), DefaultSchemaBatchAmountRangeRule(min=2.1, max=2156.1)],
    )


class DefaultSchemaBatchStore(Protocol):
    """Keeps default schema batches by code."""

    def find(self, code: str) -> DefaultSchemaBatch | None: ...

    def save(self, item: DefaultSchemaBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSchemaBatch]: ...


@dataclass
class MemoryDefaultSchemaBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSchemaBatch]
    order: list[str]

    def find(self, code: str) -> DefaultSchemaBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSchemaBatch) -> None:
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

    def list(self) -> list[DefaultSchemaBatch]:
        out: list[DefaultSchemaBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_schema_batch_store() -> DefaultSchemaBatchStore:
    return MemoryDefaultSchemaBatchStore(items={}, order=[])


@dataclass
class CachedDefaultSchemaBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSchemaBatchStore
    entries: dict[str, DefaultSchemaBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSchemaBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSchemaBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSchemaBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSchemaBatch]:
        return self.inner.list()


def new_cached_default_schema_batch_store(
    inner: MemoryDefaultSchemaBatchStore,
    ttl: int,
    clock: Clock,
) -> DefaultSchemaBatchStore:
    return CachedDefaultSchemaBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSchemaBatchQuery:
    """Selects default schema batches. Empty fields match all."""

    unit: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSchemaBatch) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSchemaBatch]) -> list[DefaultSchemaBatch]:
        matched: list[DefaultSchemaBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_schema_batches(
    store: DefaultSchemaBatchStore,
    query: DefaultSchemaBatchQuery,
) -> list[DefaultSchemaBatch]:
    return query.apply(store.list())


@dataclass
class DefaultSchemaBatchView:
    """How screens and exports show a default schema batch."""

    code: str
    name_text: str
    amount: str
    unit: str
    score: str
    status_label: str


def to_default_schema_batch_view(item: DefaultSchemaBatch) -> DefaultSchemaBatchView:
    return DefaultSchemaBatchView(
        code=truncate(item.code, 120),
        name_text=truncate(item.name, 120),
        amount=format(item.amount, ".2f"),
        unit=item.unit,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_schema_batch_views(items: list[DefaultSchemaBatch]) -> list[DefaultSchemaBatchView]:
    views: list[DefaultSchemaBatchView] = []
    for item in items:
        views.append(to_default_schema_batch_view(item))
    return views


def sum_default_schema_batch_view(view: DefaultSchemaBatchView) -> float:
    parsed_amount = float(view.amount)
    parsed_score = float(view.score)
    return parsed_amount + parsed_score


@dataclass
class DefaultSchemaBatchReport:
    """Totals of default schema batches by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_default_schema_batch_report(
    title: str,
    items: list[DefaultSchemaBatch],
    clock: Clock,
) -> DefaultSchemaBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultSchemaBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_default_schema_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_schema_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def default_schema_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
