"""Strict incident bundles: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictIncidentBundleStatus(StrEnum):
    """Where a strict incident bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictIncidentBundle:
    """The record of a strict incident bundle and its current status."""

    code: str
    name: str
    locale: str
    unit: str
    description: str
    approved: bool
    quantity: int
    status: StrictIncidentBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictIncidentBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictIncidentBundleStatus) -> bool:
        match self.status:
            case StrictIncidentBundleStatus.OPEN:
                match next_:
                    case StrictIncidentBundleStatus.IN_REVIEW | StrictIncidentBundleStatus.RESOLVED:
                        return True
                return False
            case StrictIncidentBundleStatus.IN_REVIEW:
                match next_:
                    case StrictIncidentBundleStatus.REOPENED | StrictIncidentBundleStatus.ARCHIVED:
                        return True
                return False
            case StrictIncidentBundleStatus.RESOLVED:
                match next_:
                    case StrictIncidentBundleStatus.REOPENED | StrictIncidentBundleStatus.ARCHIVED:
                        return True
                return False
            case StrictIncidentBundleStatus.REOPENED:
                return next_ == StrictIncidentBundleStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictIncidentBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict incident bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> StrictIncidentBundle:
        return StrictIncidentBundle(
            code=self.code,
            name=self.name,
            locale=self.locale,
            unit=self.unit,
            description=self.description,
            approved=self.approved,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_incident_bundle(code: str, name: str) -> StrictIncidentBundle:
    """Starts a strict incident bundle in status open."""
    return StrictIncidentBundle(
        code=code,
        name=name,
        locale="",
        unit="",
        description="",
        approved=False,
        quantity=0,
        status=StrictIncidentBundleStatus.OPEN,
    )


class StrictIncidentBundleStore(Protocol):
    """Keeps strict incident bundles by code."""

    def find(self, code: str) -> StrictIncidentBundle | None: ...

    def save(self, item: StrictIncidentBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictIncidentBundle]: ...


@dataclass
class MemoryStrictIncidentBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictIncidentBundle]
    order: list[str]

    def find(self, code: str) -> StrictIncidentBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictIncidentBundle) -> None:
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

    def list(self) -> list[StrictIncidentBundle]:
        out: list[StrictIncidentBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_incident_bundle_store() -> StrictIncidentBundleStore:
    return MemoryStrictIncidentBundleStore(items={}, order=[])


@dataclass
class CachedStrictIncidentBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictIncidentBundleStore
    entries: dict[str, StrictIncidentBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictIncidentBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictIncidentBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictIncidentBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictIncidentBundle]:
        return self.inner.list()


def new_cached_strict_incident_bundle_store(
    inner: MemoryStrictIncidentBundleStore,
    ttl: int,
    clock: Clock,
) -> StrictIncidentBundleStore:
    return CachedStrictIncidentBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictIncidentBundleQuery:
    """Selects strict incident bundles. Empty fields match all."""

    locale: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictIncidentBundle) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictIncidentBundle]) -> list[StrictIncidentBundle]:
        matched: list[StrictIncidentBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_incident_bundles(
    store: StrictIncidentBundleStore,
    query: StrictIncidentBundleQuery,
) -> list[StrictIncidentBundle]:
    return query.apply(store.list())


@dataclass
class StrictIncidentBundleView:
    """How screens and exports show a strict incident bundle."""

    code: str
    name: str
    locale: str
    unit_text: str
    description: str
    approved: str
    quantity: str
    status_label: str


def to_strict_incident_bundle_view(item: StrictIncidentBundle) -> StrictIncidentBundleView:
    return StrictIncidentBundleView(
        code=truncate(item.code, 64),
        name=item.name,
        locale=truncate(item.locale, 80),
        unit_text=truncate(item.unit, 64),
        description=item.description,
        approved=f"{item.approved}",
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_strict_incident_bundle_views(items: list[StrictIncidentBundle]) -> list[StrictIncidentBundleView]:
    views: list[StrictIncidentBundleView] = []
    for item in items:
        views.append(to_strict_incident_bundle_view(item))
    return views


def sum_strict_incident_bundle_view(view: StrictIncidentBundleView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class StrictIncidentBundleReport:
    """Totals of strict incident bundles by locale."""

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


def build_strict_incident_bundle_report(
    title: str,
    items: list[StrictIncidentBundle],
    clock: Clock,
) -> StrictIncidentBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictIncidentBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_strict_incident_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-incident-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_strict_incident_bundle(score: float) -> str:
    """Names the band a strict incident bundle score falls in."""
    if score < 4.5:
        return "critical"
    if score < 54.7:
        return "minimal"
    if score < 93.0:
        return "elevated"
    return "ok"


def normalize_strict_incident_bundle_code(code: str) -> str:
    """Puts a strict incident bundle code in its canonical SIB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SIB-"):
        return clean
    return f"SIB-{clean.replace(' ', '-')}"
