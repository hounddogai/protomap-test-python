"""Glossary term mappings: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermMappingStatus(StrEnum):
    """Where a glossary term mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlossaryTermMapping:
    """A glossary term mapping as the glossary term team keeps it."""

    code: str
    name: str
    label: str
    quantity: int
    country: str
    owner_team: str
    priority: int
    title: str
    status: GlossaryTermMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermMappingStatus) -> bool:
        match self.status:
            case GlossaryTermMappingStatus.CREATED:
                return next_ == GlossaryTermMappingStatus.PUBLISHED or next_ == GlossaryTermMappingStatus.RETIRED
            case GlossaryTermMappingStatus.VALIDATED:
                return next_ == GlossaryTermMappingStatus.RETIRED
            case GlossaryTermMappingStatus.PUBLISHED:
                return next_ == GlossaryTermMappingStatus.RETIRED
        return False

    def move_to(self, next_: GlossaryTermMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'glossary term mapping'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.priority) + float(self.quantity), 2)

    def copy(self) -> GlossaryTermMapping:
        return GlossaryTermMapping(
            code=self.code,
            name=self.name,
            label=self.label,
            quantity=self.quantity,
            country=self.country,
            owner_team=self.owner_team,
            priority=self.priority,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_glossary_term_mapping(code: str, name: str) -> GlossaryTermMapping:
    """Starts a glossary term mapping in status created."""
    return GlossaryTermMapping(
        code=code,
        name=name,
        label="",
        quantity=0,
        country="",
        owner_team="",
        priority=0,
        title="",
        status=GlossaryTermMappingStatus.CREATED,
    )


class GlossaryTermMappingRule(Protocol):
    """A rule a glossary term mapping must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermMapping) -> list[str]: ...


@dataclass
class GlossaryTermMappingRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermMappingCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermMappingCountryLengthRule:
    max_length: int

    def check(self, item: GlossaryTermMapping) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermMappingAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlossaryTermMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class GlossaryTermMappingValidator:
    """Runs every rule of a glossary term mapping."""

    rules: list[GlossaryTermMappingRule]

    def validate(self, item: GlossaryTermMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_mapping_validator() -> GlossaryTermMappingValidator:
    return GlossaryTermMappingValidator(
        rules=[GlossaryTermMappingRequiredCodeRule(message="glossary term mapping needs a value"), GlossaryTermMappingCodePrefixRule(prefix="ACM"), GlossaryTermMappingCountryLengthRule(max_length=3600), GlossaryTermMappingAllowedLabelRule(allowed=["scheduled", "seasonal", "scheduled"])],
    )


class GlossaryTermMappingStore(Protocol):
    """Keeps glossary term mappings by code."""

    def find(self, code: str) -> GlossaryTermMapping | None: ...

    def save(self, item: GlossaryTermMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermMapping]: ...


@dataclass
class MemoryGlossaryTermMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermMapping]
    order: list[str]

    def find(self, code: str) -> GlossaryTermMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermMapping) -> None:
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

    def list(self) -> list[GlossaryTermMapping]:
        out: list[GlossaryTermMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_mapping_store() -> GlossaryTermMappingStore:
    return MemoryGlossaryTermMappingStore(items={}, order=[])


@dataclass
class CachedGlossaryTermMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermMappingStore
    entries: dict[str, GlossaryTermMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermMapping]:
        return self.inner.list()


def new_cached_glossary_term_mapping_store(
    inner: MemoryGlossaryTermMappingStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermMappingStore:
    return CachedGlossaryTermMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermMappingQuery:
    """Selects glossary term mappings. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermMapping) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermMapping]) -> list[GlossaryTermMapping]:
        matched: list[GlossaryTermMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_mappings(
    store: GlossaryTermMappingStore,
    query: GlossaryTermMappingQuery,
) -> list[GlossaryTermMapping]:
    return query.apply(store.list())


@dataclass
class GlossaryTermMappingView:
    """How screens and exports show a glossary term mapping."""

    code: str
    name: str
    label_text: str
    quantity: str
    country: str
    owner_team_text: str
    priority_text: str
    title_text: str
    status_label: str


def to_glossary_term_mapping_view(item: GlossaryTermMapping) -> GlossaryTermMappingView:
    return GlossaryTermMappingView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 80),
        label_text=item.label,
        quantity=str(item.quantity),
        country=truncate(item.country, 120),
        owner_team_text=item.owner_team,
        priority_text=str(item.priority),
        title_text=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_mapping_views(items: list[GlossaryTermMapping]) -> list[GlossaryTermMappingView]:
    views: list[GlossaryTermMappingView] = []
    for item in items:
        views.append(to_glossary_term_mapping_view(item))
    return views


def sum_glossary_term_mapping_view(view: GlossaryTermMappingView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_priority = int(view.priority_text)
    return float(parsed_quantity) + float(parsed_priority)


@dataclass
class GlossaryTermMappingReport:
    """Totals of glossary term mappings by country."""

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


def build_glossary_term_mapping_report(
    title: str,
    items: list[GlossaryTermMapping],
    clock: Clock,
) -> GlossaryTermMappingReport:
    groups: dict[str, list[GlossaryTermMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return GlossaryTermMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermMappingDesk:
    """Moves glossary term mappings through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermMappingStore
    validator: GlossaryTermMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermMappingStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermMappingStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_glossary_term_mapping_desk(store: GlossaryTermMappingStore, clock: Clock) -> GlossaryTermMappingDesk:
    return GlossaryTermMappingDesk(
        store=store,
        validator=default_glossary_term_mapping_validator(),
        clock=clock,
        journal=[],
    )


def classify_glossary_term_mapping(score: float) -> str:
    """Names the band a glossary term mapping score falls in."""
    if score < 12.2:
        return "low"
    if score < 96.8:
        return "ok"
    return "high"


def glossary_term_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def glossary_term_mapping_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
