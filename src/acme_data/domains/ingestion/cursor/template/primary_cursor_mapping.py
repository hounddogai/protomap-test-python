"""Primary cursor mappings: the record, its validation rules, stores, views, reports, and policies."""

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


class PrimaryCursorMappingStatus(StrEnum):
    """Where a primary cursor mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryCursorMapping:
    """One primary cursor mapping, with what the planners need to act on it."""

    code: str
    label: str
    name: str
    limit: int
    discount: float
    currency: str
    timezone: str
    description: str
    country: str
    contact_email: str
    status: PrimaryCursorMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCursorMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryCursorMappingStatus) -> bool:
        match self.status:
            case PrimaryCursorMappingStatus.PROPOSED:
                match next_:
                    case PrimaryCursorMappingStatus.APPROVED | PrimaryCursorMappingStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryCursorMappingStatus.APPROVED:
                match next_:
                    case PrimaryCursorMappingStatus.REJECTED | PrimaryCursorMappingStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryCursorMappingStatus.REJECTED:
                return next_ == PrimaryCursorMappingStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryCursorMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary cursor mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary cursor mapping'} {self.code}"

    def projected_value(self) -> float:
        return round(self.discount - float(self.limit), 2)

    def copy(self) -> PrimaryCursorMapping:
        return PrimaryCursorMapping(
            code=self.code,
            label=self.label,
            name=self.name,
            limit=self.limit,
            discount=self.discount,
            currency=self.currency,
            timezone=self.timezone,
            description=self.description,
            country=self.country,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_cursor_mapping(code: str, label: str) -> PrimaryCursorMapping:
    """Starts a primary cursor mapping in status proposed."""
    return PrimaryCursorMapping(
        code=code,
        label=label,
        name="",
        limit=0,
        discount=0.0,
        currency="",
        timezone="",
        description="",
        country="",
        contact_email="",
        status=PrimaryCursorMappingStatus.PROPOSED,
    )


class PrimaryCursorMappingRule(Protocol):
    """A rule a primary cursor mapping must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCursorMapping) -> list[str]: ...


@dataclass
class PrimaryCursorMappingRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCursorMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCursorMappingAllowedCountryRule:
    allowed: list[str]

    def check(self, item: PrimaryCursorMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is duplicated"]
        return []


@dataclass
class PrimaryCursorMappingCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryCursorMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryCursorMappingLimitRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCursorMapping) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCursorMappingValidator:
    """Runs every rule of a primary cursor mapping."""

    rules: list[PrimaryCursorMappingRule]

    def validate(self, item: PrimaryCursorMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCursorMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCursorMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_cursor_mapping_validator() -> PrimaryCursorMappingValidator:
    return PrimaryCursorMappingValidator(
        rules=[PrimaryCursorMappingRequiredCodeRule(message="primary cursor mapping needs this field"), PrimaryCursorMappingAllowedCountryRule(allowed=["lenient"]), PrimaryCursorMappingCodePrefixRule(prefix="Q"), PrimaryCursorMappingLimitRangeRule(min=32, max=3600)],
    )


class PrimaryCursorMappingStore(Protocol):
    """Keeps primary cursor mappings by code."""

    def find(self, code: str) -> PrimaryCursorMapping | None: ...

    def save(self, item: PrimaryCursorMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCursorMapping]: ...


@dataclass
class MemoryPrimaryCursorMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCursorMapping]
    order: list[str]

    def find(self, code: str) -> PrimaryCursorMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCursorMapping) -> None:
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

    def list(self) -> list[PrimaryCursorMapping]:
        out: list[PrimaryCursorMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_cursor_mapping_store() -> PrimaryCursorMappingStore:
    return MemoryPrimaryCursorMappingStore(items={}, order=[])


@dataclass
class CachedPrimaryCursorMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCursorMappingStore
    entries: dict[str, PrimaryCursorMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCursorMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCursorMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCursorMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCursorMapping]:
        return self.inner.list()


def new_cached_primary_cursor_mapping_store(
    inner: MemoryPrimaryCursorMappingStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCursorMappingStore:
    return CachedPrimaryCursorMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCursorMappingQuery:
    """Selects primary cursor mappings. Empty fields match all."""

    country: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCursorMapping) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCursorMapping]) -> list[PrimaryCursorMapping]:
        matched: list[PrimaryCursorMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_cursor_mappings(
    store: PrimaryCursorMappingStore,
    query: PrimaryCursorMappingQuery,
) -> list[PrimaryCursorMapping]:
    return query.apply(store.list())


@dataclass
class PrimaryCursorMappingView:
    """How screens and exports show a primary cursor mapping."""

    code: str
    label: str
    name: str
    limit: str
    discount: str
    currency: str
    timezone_text: str
    description: str
    country: str
    contact_email: str
    status_label: str


def to_primary_cursor_mapping_view(item: PrimaryCursorMapping) -> PrimaryCursorMappingView:
    return PrimaryCursorMappingView(
        code=item.code,
        label=item.label,
        name=item.name,
        limit=str(item.limit),
        discount=format(item.discount, ".2f"),
        currency=item.currency,
        timezone_text=truncate(item.timezone, 120),
        description=item.description,
        country=truncate(item.country, 40),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_primary_cursor_mapping_views(items: list[PrimaryCursorMapping]) -> list[PrimaryCursorMappingView]:
    views: list[PrimaryCursorMappingView] = []
    for item in items:
        views.append(to_primary_cursor_mapping_view(item))
    return views


def sum_primary_cursor_mapping_view(view: PrimaryCursorMappingView) -> float:
    parsed_limit = int(view.limit)
    parsed_discount = float(view.discount)
    return float(parsed_limit) + parsed_discount


@dataclass
class PrimaryCursorMappingReport:
    """Totals of primary cursor mappings by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_primary_cursor_mapping_report(
    title: str,
    items: list[PrimaryCursorMapping],
    clock: Clock,
) -> PrimaryCursorMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryCursorMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_cursor_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64576.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64576.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_primary_cursor_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-cursor-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_cursor_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_primary_cursor_mapping(score: float) -> str:
    """Names the band a primary cursor mapping score falls in."""
    if score < 38.7:
        return "critical"
    if score < 52.7:
        return "minimal"
    if score < 56.0:
        return "elevated"
    return "watch"
