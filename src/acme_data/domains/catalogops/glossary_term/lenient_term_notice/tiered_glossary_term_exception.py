"""Tiered glossary term exceptions: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredGlossaryTermExceptionStatus(StrEnum):
    """Where a tiered glossary term exception is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredGlossaryTermException:
    """One tiered glossary term exception, with what the planners need to act on it."""

    code: str
    title: str
    visible: bool
    floor_value: float
    freshness_hours: int
    budget: float
    discount: float
    status: TieredGlossaryTermExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGlossaryTermExceptionStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredGlossaryTermExceptionStatus) -> bool:
        match self.status:
            case TieredGlossaryTermExceptionStatus.REQUESTED:
                match next_:
                    case TieredGlossaryTermExceptionStatus.GRANTED | TieredGlossaryTermExceptionStatus.REVOKED:
                        return True
                return False
            case TieredGlossaryTermExceptionStatus.GRANTED:
                match next_:
                    case TieredGlossaryTermExceptionStatus.REVOKED | TieredGlossaryTermExceptionStatus.EXPIRED:
                        return True
                return False
            case TieredGlossaryTermExceptionStatus.REVOKED:
                return next_ == TieredGlossaryTermExceptionStatus.EXPIRED
        return False

    def move_to(self, next_: TieredGlossaryTermExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered glossary term exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered glossary term exception'} {self.code}"

    def effective_total(self) -> float:
        return round(self.floor_value * float(self.freshness_hours), 2)

    def copy(self) -> TieredGlossaryTermException:
        return TieredGlossaryTermException(
            code=self.code,
            title=self.title,
            visible=self.visible,
            floor_value=self.floor_value,
            freshness_hours=self.freshness_hours,
            budget=self.budget,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_glossary_term_exception(code: str, title: str) -> TieredGlossaryTermException:
    """Starts a tiered glossary term exception in status requested."""
    return TieredGlossaryTermException(
        code=code,
        title=title,
        visible=False,
        floor_value=0.0,
        freshness_hours=0,
        budget=0.0,
        discount=0.0,
        status=TieredGlossaryTermExceptionStatus.REQUESTED,
    )


class TieredGlossaryTermExceptionStore(Protocol):
    """Keeps tiered glossary term exceptions by code."""

    def find(self, code: str) -> TieredGlossaryTermException | None: ...

    def save(self, item: TieredGlossaryTermException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredGlossaryTermException]: ...


@dataclass
class MemoryTieredGlossaryTermExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredGlossaryTermException]
    order: list[str]

    def find(self, code: str) -> TieredGlossaryTermException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredGlossaryTermException) -> None:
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

    def list(self) -> list[TieredGlossaryTermException]:
        out: list[TieredGlossaryTermException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_glossary_term_exception_store() -> TieredGlossaryTermExceptionStore:
    return MemoryTieredGlossaryTermExceptionStore(items={}, order=[])


@dataclass
class CachedTieredGlossaryTermExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredGlossaryTermExceptionStore
    entries: dict[str, TieredGlossaryTermException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredGlossaryTermException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredGlossaryTermException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredGlossaryTermException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredGlossaryTermException]:
        return self.inner.list()


def new_cached_tiered_glossary_term_exception_store(
    inner: MemoryTieredGlossaryTermExceptionStore,
    ttl: int,
    clock: Clock,
) -> TieredGlossaryTermExceptionStore:
    return CachedTieredGlossaryTermExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredGlossaryTermExceptionQuery:
    """Selects tiered glossary term exceptions. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredGlossaryTermException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredGlossaryTermException]) -> list[TieredGlossaryTermException]:
        matched: list[TieredGlossaryTermException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_glossary_term_exceptions(
    store: TieredGlossaryTermExceptionStore,
    query: TieredGlossaryTermExceptionQuery,
) -> list[TieredGlossaryTermException]:
    return query.apply(store.list())


@dataclass
class TieredGlossaryTermExceptionView:
    """How screens and exports show a tiered glossary term exception."""

    code_text: str
    title: str
    visible: str
    floor_value: str
    freshness_hours_text: str
    budget_text: str
    discount: str
    status_label: str


def to_tiered_glossary_term_exception_view(item: TieredGlossaryTermException) -> TieredGlossaryTermExceptionView:
    return TieredGlossaryTermExceptionView(
        code_text=item.code,
        title=item.title,
        visible=f"{item.visible}",
        floor_value=format(item.floor_value, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        budget_text=format(item.budget, ".2f"),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_glossary_term_exception_views(
    items: list[TieredGlossaryTermException],
) -> list[TieredGlossaryTermExceptionView]:
    views: list[TieredGlossaryTermExceptionView] = []
    for item in items:
        views.append(to_tiered_glossary_term_exception_view(item))
    return views


def sum_tiered_glossary_term_exception_view(view: TieredGlossaryTermExceptionView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_budget = float(view.budget_text)
    return parsed_floor_value + float(parsed_freshness_hours) + parsed_budget


@dataclass
class TieredGlossaryTermExceptionReport:
    """Totals of tiered glossary term exceptions by title."""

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


def build_tiered_glossary_term_exception_report(
    title: str,
    items: list[TieredGlossaryTermException],
    clock: Clock,
) -> TieredGlossaryTermExceptionReport:
    groups: dict[str, list[TieredGlossaryTermException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredGlossaryTermException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return TieredGlossaryTermExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_tiered_glossary_term_exception_code(code: str) -> str:
    """Puts a tiered glossary term exception code in its canonical TGTE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TGTE-"):
        return clean
    return f"TGTE-{clean.replace(' ', '-')}"


def tiered_glossary_term_exception_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
