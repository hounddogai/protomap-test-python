"""Consent baselines: the record, its stores, views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.rollup.consent_claim import consent_claim_bucket
from acme_data.domains.governance.consent.rollup.consent_entry import ConsentEntry
from acme_data.domains.governance.masking_rule.preference.masking_rule_preference import (
    MaskingRulePreference,
    masking_rule_preference_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentBaselineStatus(StrEnum):
    """Where a consent baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsentBaseline:
    """One consent baseline, with what the planners need to act on it."""

    code: str
    label: str
    approved: bool
    description: str
    weight: float
    status: ConsentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsentBaselineStatus) -> bool:
        match self.status:
            case ConsentBaselineStatus.OPEN:
                return next_ == ConsentBaselineStatus.RESOLVED or next_ == ConsentBaselineStatus.REOPENED
            case ConsentBaselineStatus.IN_REVIEW:
                match next_:
                    case ConsentBaselineStatus.RESOLVED:
                        return True
                return False
            case ConsentBaselineStatus.RESOLVED:
                match next_:
                    case ConsentBaselineStatus.REOPENED | ConsentBaselineStatus.ARCHIVED:
                        return True
                return False
            case ConsentBaselineStatus.REOPENED:
                return next_ == ConsentBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: ConsentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> ConsentBaseline:
        return ConsentBaseline(
            code=self.code,
            label=self.label,
            approved=self.approved,
            description=self.description,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consent_baseline(code: str, label: str) -> ConsentBaseline:
    """Starts a consent baseline in status open."""
    return ConsentBaseline(
        code=code,
        label=label,
        approved=False,
        description="",
        weight=0.0,
        status=ConsentBaselineStatus.OPEN,
    )


class ConsentBaselineStore(Protocol):
    """Keeps consent baselines by code."""

    def find(self, code: str) -> ConsentBaseline | None: ...

    def save(self, item: ConsentBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentBaseline]: ...


@dataclass
class MemoryConsentBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentBaseline]
    order: list[str]

    def find(self, code: str) -> ConsentBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentBaseline) -> None:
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

    def list(self) -> list[ConsentBaseline]:
        out: list[ConsentBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_baseline_store() -> ConsentBaselineStore:
    return MemoryConsentBaselineStore(items={}, order=[])


@dataclass
class CachedConsentBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentBaselineStore
    entries: dict[str, ConsentBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentBaseline]:
        return self.inner.list()


def new_cached_consent_baseline_store(
    inner: MemoryConsentBaselineStore,
    ttl: int,
    clock: Clock,
) -> ConsentBaselineStore:
    return CachedConsentBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentBaselineQuery:
    """Selects consent baselines. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentBaseline]) -> list[ConsentBaseline]:
        matched: list[ConsentBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_baselines(store: ConsentBaselineStore, query: ConsentBaselineQuery) -> list[ConsentBaseline]:
    return query.apply(store.list())


@dataclass
class ConsentBaselineView:
    """How screens and exports show a consent baseline."""

    code_text: str
    label: str
    approved: str
    description_text: str
    weight: str
    status_label: str


def to_consent_baseline_view(item: ConsentBaseline) -> ConsentBaselineView:
    return ConsentBaselineView(
        code_text=item.code,
        label=truncate(item.label, 64),
        approved=f"{item.approved}",
        description_text=truncate(item.description, 120),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_consent_baseline_views(items: list[ConsentBaseline]) -> list[ConsentBaselineView]:
    views: list[ConsentBaselineView] = []
    for item in items:
        views.append(to_consent_baseline_view(item))
    return views


def sum_consent_baseline_view(view: ConsentBaselineView) -> float:
    parsed_weight = float(view.weight)
    return parsed_weight


@dataclass
class ConsentBaselineReport:
    """Totals of consent baselines by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_consent_baseline_report(title: str, items: list[ConsentBaseline], clock: Clock) -> ConsentBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ConsentBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consent_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72537.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72537.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_consent_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def consent_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_consent_baseline_code(code: str) -> str:
    """Puts a consent baseline code in its canonical CB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CB-"):
        return clean
    return f"CB-{clean.replace(' ', '-')}"


def summarize_masking_rule_preferences_for_baseline(items: list[MaskingRulePreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_consent_baselines_from_preference(items: list[MaskingRulePreference]) -> list[ConsentBaseline]:
    out: list[ConsentBaseline] = []
    for item in items:
        derived = new_consent_baseline(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_consent_baseline(item: ConsentBaseline) -> str:
    return masking_rule_preference_bucket(item.measured_value())


def summarize_consent_entries_for_baseline(items: list[ConsentEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_consent_baselines_from_entry(items: list[ConsentEntry]) -> list[ConsentBaseline]:
    out: list[ConsentBaseline] = []
    for item in items:
        derived = new_consent_baseline(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_consent_baseline_extra(item: ConsentBaseline) -> str:
    return consent_claim_bucket(item.measured_value())
