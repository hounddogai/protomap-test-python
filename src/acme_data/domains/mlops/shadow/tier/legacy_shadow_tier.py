"""Legacy shadow tiers: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.slot.evaluation_mapping import EvaluationMapping, evaluation_mapping_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyShadowTierStatus(StrEnum):
    """Where a legacy shadow tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyShadowTier:
    """One legacy shadow tier, with what the planners need to act on it."""

    code: str
    label: str
    drift: float
    checksum: str
    locale: str
    status: LegacyShadowTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyShadowTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyShadowTierStatus) -> bool:
        match self.status:
            case LegacyShadowTierStatus.OPEN:
                return next_ == LegacyShadowTierStatus.RESOLVED
            case LegacyShadowTierStatus.IN_REVIEW:
                return next_ == LegacyShadowTierStatus.REOPENED
            case LegacyShadowTierStatus.RESOLVED:
                match next_:
                    case LegacyShadowTierStatus.REOPENED:
                        return True
                return False
            case LegacyShadowTierStatus.REOPENED:
                return next_ == LegacyShadowTierStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyShadowTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy shadow tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy shadow tier'} {self.code}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> LegacyShadowTier:
        return LegacyShadowTier(
            code=self.code,
            label=self.label,
            drift=self.drift,
            checksum=self.checksum,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_shadow_tier(code: str, label: str) -> LegacyShadowTier:
    """Starts a legacy shadow tier in status open."""
    return LegacyShadowTier(
        code=code,
        label=label,
        drift=0.0,
        checksum="",
        locale="",
        status=LegacyShadowTierStatus.OPEN,
    )


class LegacyShadowTierRule(Protocol):
    """A rule a legacy shadow tier must pass. Check returns its problems, or none."""

    def check(self, item: LegacyShadowTier) -> list[str]: ...


@dataclass
class LegacyShadowTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyShadowTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class LegacyShadowTierLocaleLengthRule:
    max_length: int

    def check(self, item: LegacyShadowTier) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyShadowTierCodeLengthRule:
    max_length: int

    def check(self, item: LegacyShadowTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyShadowTierDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyShadowTier) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyShadowTierChecksumLengthRule:
    max_length: int

    def check(self, item: LegacyShadowTier) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyShadowTierLabelLengthRule:
    max_length: int

    def check(self, item: LegacyShadowTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyShadowTierValidator:
    """Runs every rule of a legacy shadow tier."""

    rules: list[LegacyShadowTierRule]

    def validate(self, item: LegacyShadowTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyShadowTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyShadowTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_shadow_tier_validator() -> LegacyShadowTierValidator:
    return LegacyShadowTierValidator(
        rules=[LegacyShadowTierAllowedCodeRule(allowed=["strict", "manual", "global"]), LegacyShadowTierLocaleLengthRule(max_length=16), LegacyShadowTierCodeLengthRule(max_length=120), LegacyShadowTierDriftRangeRule(min=3.5, max=1957.1), LegacyShadowTierChecksumLengthRule(max_length=16), LegacyShadowTierLabelLengthRule(max_length=16)],
    )


class LegacyShadowTierStore(Protocol):
    """Keeps legacy shadow tiers by code."""

    def find(self, code: str) -> LegacyShadowTier | None: ...

    def save(self, item: LegacyShadowTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyShadowTier]: ...


@dataclass
class MemoryLegacyShadowTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyShadowTier]
    order: list[str]

    def find(self, code: str) -> LegacyShadowTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyShadowTier) -> None:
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

    def list(self) -> list[LegacyShadowTier]:
        out: list[LegacyShadowTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_shadow_tier_store() -> LegacyShadowTierStore:
    return MemoryLegacyShadowTierStore(items={}, order=[])


@dataclass
class CachedLegacyShadowTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyShadowTierStore
    entries: dict[str, LegacyShadowTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyShadowTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyShadowTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyShadowTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyShadowTier]:
        return self.inner.list()


def new_cached_legacy_shadow_tier_store(
    inner: MemoryLegacyShadowTierStore,
    ttl: int,
    clock: Clock,
) -> LegacyShadowTierStore:
    return CachedLegacyShadowTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyShadowTierQuery:
    """Selects legacy shadow tiers. Empty fields match all."""

    locale: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyShadowTier) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyShadowTier]) -> list[LegacyShadowTier]:
        matched: list[LegacyShadowTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_shadow_tiers(store: LegacyShadowTierStore, query: LegacyShadowTierQuery) -> list[LegacyShadowTier]:
    return query.apply(store.list())


@dataclass
class LegacyShadowTierView:
    """How screens and exports show a legacy shadow tier."""

    code: str
    label_text: str
    drift: str
    checksum: str
    locale: str
    status_label: str


def to_legacy_shadow_tier_view(item: LegacyShadowTier) -> LegacyShadowTierView:
    return LegacyShadowTierView(
        code=item.code,
        label_text=item.label,
        drift=format(item.drift, ".2f"),
        checksum=item.checksum,
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_shadow_tier_views(items: list[LegacyShadowTier]) -> list[LegacyShadowTierView]:
    views: list[LegacyShadowTierView] = []
    for item in items:
        views.append(to_legacy_shadow_tier_view(item))
    return views


def sum_legacy_shadow_tier_view(view: LegacyShadowTierView) -> float:
    parsed_drift = float(view.drift)
    return parsed_drift


@dataclass
class LegacyShadowTierReport:
    """Totals of legacy shadow tiers by locale."""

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


def build_legacy_shadow_tier_report(
    title: str,
    items: list[LegacyShadowTier],
    clock: Clock,
) -> LegacyShadowTierReport:
    groups: dict[str, list[LegacyShadowTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyShadowTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LegacyShadowTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyShadowTierManager:
    """Moves legacy shadow tiers through their life cycle and keeps a journal of what it did."""

    store: LegacyShadowTierStore
    validator: LegacyShadowTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy shadow tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyShadowTierStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy shadow tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyShadowTierStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_legacy_shadow_tier_manager(store: LegacyShadowTierStore, clock: Clock) -> LegacyShadowTierManager:
    return LegacyShadowTierManager(
        store=store,
        validator=default_legacy_shadow_tier_validator(),
        clock=clock,
        journal=[],
    )


def legacy_shadow_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_legacy_shadow_tier_code(code: str) -> str:
    """Puts a legacy shadow tier code in its canonical LST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LST-"):
        return clean
    return f"LST-{clean.replace(' ', '-')}"


def summarize_evaluation_mappings_for_tier(items: list[EvaluationMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_legacy_shadow_tiers_from_mapping(items: list[EvaluationMapping]) -> list[LegacyShadowTier]:
    out: list[LegacyShadowTier] = []
    for item in items:
        derived = new_legacy_shadow_tier(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_legacy_shadow_tier(item: LegacyShadowTier) -> str:
    return evaluation_mapping_bucket(item.measured_value())
