"""Glossary term overrides: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermOverrideStatus(StrEnum):
    """Where a glossary term override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlossaryTermOverride:
    """The record of a glossary term override and its current status."""

    code: str
    title: str
    budget: float
    region: str
    ratio: float
    model_id: str
    revision: int
    status: GlossaryTermOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermOverrideStatus) -> bool:
        match self.status:
            case GlossaryTermOverrideStatus.OPEN:
                match next_:
                    case GlossaryTermOverrideStatus.RESOLVED | GlossaryTermOverrideStatus.REOPENED:
                        return True
                return False
            case GlossaryTermOverrideStatus.IN_REVIEW:
                return next_ == GlossaryTermOverrideStatus.REOPENED or next_ == GlossaryTermOverrideStatus.ARCHIVED
            case GlossaryTermOverrideStatus.RESOLVED:
                return next_ == GlossaryTermOverrideStatus.ARCHIVED
            case GlossaryTermOverrideStatus.REOPENED:
                match next_:
                    case GlossaryTermOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(self.ratio * self.budget, 2)

    def copy(self) -> GlossaryTermOverride:
        return GlossaryTermOverride(
            code=self.code,
            title=self.title,
            budget=self.budget,
            region=self.region,
            ratio=self.ratio,
            model_id=self.model_id,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_glossary_term_override(code: str, title: str) -> GlossaryTermOverride:
    """Starts a glossary term override in status open."""
    return GlossaryTermOverride(
        code=code,
        title=title,
        budget=0.0,
        region="",
        ratio=0.0,
        model_id="",
        revision=0,
        status=GlossaryTermOverrideStatus.OPEN,
    )


class GlossaryTermOverrideRule(Protocol):
    """A rule a glossary term override must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermOverride) -> list[str]: ...


@dataclass
class GlossaryTermOverrideTitleLengthRule:
    max_length: int

    def check(self, item: GlossaryTermOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermOverrideRequiredRegionRule:
    message: str

    def check(self, item: GlossaryTermOverride) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermOverrideRequiredModelIdRule:
    message: str

    def check(self, item: GlossaryTermOverride) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermOverrideRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermOverride) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermOverrideAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: GlossaryTermOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is out of range"]
        return []


@dataclass
class GlossaryTermOverrideValidator:
    """Runs every rule of a glossary term override."""

    rules: list[GlossaryTermOverrideRule]

    def validate(self, item: GlossaryTermOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_override_validator() -> GlossaryTermOverrideValidator:
    return GlossaryTermOverrideValidator(
        rules=[GlossaryTermOverrideTitleLengthRule(max_length=80), GlossaryTermOverrideRequiredRegionRule(message="glossary term override needs this field"), GlossaryTermOverrideRequiredModelIdRule(message="glossary term override needs this field"), GlossaryTermOverrideRatioRangeRule(min=7.9, max=1065.3), GlossaryTermOverrideAllowedModelIdRule(allowed=["legacy"])],
    )


class GlossaryTermOverrideStore(Protocol):
    """Keeps glossary term overrides by code."""

    def find(self, code: str) -> GlossaryTermOverride | None: ...

    def save(self, item: GlossaryTermOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermOverride]: ...


@dataclass
class MemoryGlossaryTermOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermOverride]
    order: list[str]

    def find(self, code: str) -> GlossaryTermOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermOverride) -> None:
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

    def list(self) -> list[GlossaryTermOverride]:
        out: list[GlossaryTermOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_override_store() -> GlossaryTermOverrideStore:
    return MemoryGlossaryTermOverrideStore(items={}, order=[])


@dataclass
class CachedGlossaryTermOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermOverrideStore
    entries: dict[str, GlossaryTermOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermOverride]:
        return self.inner.list()


def new_cached_glossary_term_override_store(
    inner: MemoryGlossaryTermOverrideStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermOverrideStore:
    return CachedGlossaryTermOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermOverrideQuery:
    """Selects glossary term overrides. Empty fields match all."""

    region: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermOverride) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermOverride]) -> list[GlossaryTermOverride]:
        matched: list[GlossaryTermOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_overrides(
    store: GlossaryTermOverrideStore,
    query: GlossaryTermOverrideQuery,
) -> list[GlossaryTermOverride]:
    return query.apply(store.list())


@dataclass
class GlossaryTermOverrideReport:
    """Totals of glossary term overrides by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_glossary_term_override_report(
    title: str,
    items: list[GlossaryTermOverride],
    clock: Clock,
) -> GlossaryTermOverrideReport:
    groups: dict[str, list[GlossaryTermOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return GlossaryTermOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermOverrideManager:
    """Moves glossary term overrides through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermOverrideStore
    validator: GlossaryTermOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term override {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_glossary_term_override_manager(
    store: GlossaryTermOverrideStore,
    clock: Clock,
) -> GlossaryTermOverrideManager:
    return GlossaryTermOverrideManager(
        store=store,
        validator=default_glossary_term_override_validator(),
        clock=clock,
        journal=[],
    )


def glossary_term_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def glossary_term_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def glossary_term_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80097.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80097.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_glossary_term_override(score: float) -> str:
    """Names the band a glossary term override score falls in."""
    if score < 13.6:
        return "minimal"
    if score < 77.8:
        return "high"
    return "ok"
