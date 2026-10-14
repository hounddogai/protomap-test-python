"""Throttle estimates: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_review.adaptive_connector_review import (
    normalize_adaptive_connector_review_code,
)
from acme_data.domains.ingestion.connector.connector_review.global_connector_budget import GlobalConnectorBudget
from acme_data.domains.ingestion.mapping.mapping_quota.primary_mapping_rollup import primary_mapping_rollup_weight
from acme_data.domains.ingestion.mapping.mapping_quota.strict_mapping_draft import StrictMappingDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ThrottleEstimateStatus(StrEnum):
    """Where a throttle estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ThrottleEstimate:
    """One throttle estimate, with what the planners need to act on it."""

    code: str
    label: str
    ceiling: float
    priority: int
    retries: int
    notes: str
    status: ThrottleEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ThrottleEstimateStatus) -> bool:
        match self.status:
            case ThrottleEstimateStatus.OPEN:
                return next_ == ThrottleEstimateStatus.ARCHIVED
            case ThrottleEstimateStatus.IN_REVIEW:
                return next_ == ThrottleEstimateStatus.ARCHIVED
            case ThrottleEstimateStatus.RESOLVED:
                match next_:
                    case ThrottleEstimateStatus.ARCHIVED:
                        return True
                return False
            case ThrottleEstimateStatus.REOPENED:
                match next_:
                    case ThrottleEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.priority) * float(self.retries), 2)

    def copy(self) -> ThrottleEstimate:
        return ThrottleEstimate(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            priority=self.priority,
            retries=self.retries,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_throttle_estimate(code: str, label: str) -> ThrottleEstimate:
    """Starts a throttle estimate in status open."""
    return ThrottleEstimate(
        code=code,
        label=label,
        ceiling=0.0,
        priority=0,
        retries=0,
        notes="",
        status=ThrottleEstimateStatus.OPEN,
    )


class ThrottleEstimateRule(Protocol):
    """A rule a throttle estimate must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleEstimate) -> list[str]: ...


@dataclass
class ThrottleEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ThrottleEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class ThrottleEstimateRequiredCodeRule:
    message: str

    def check(self, item: ThrottleEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleEstimateCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleEstimateValidator:
    """Runs every rule of a throttle estimate."""

    rules: list[ThrottleEstimateRule]

    def validate(self, item: ThrottleEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_estimate_validator() -> ThrottleEstimateValidator:
    return ThrottleEstimateValidator(
        rules=[ThrottleEstimateAllowedCodeRule(allowed=["regional", "scheduled"]), ThrottleEstimateRequiredCodeRule(message="throttle estimate needs this field"), ThrottleEstimateCodePrefixRule(prefix="REF")],
    )


class ThrottleEstimateStore(Protocol):
    """Keeps throttle estimates by code."""

    def find(self, code: str) -> ThrottleEstimate | None: ...

    def save(self, item: ThrottleEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleEstimate]: ...


@dataclass
class MemoryThrottleEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleEstimate]
    order: list[str]

    def find(self, code: str) -> ThrottleEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleEstimate) -> None:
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

    def list(self) -> list[ThrottleEstimate]:
        out: list[ThrottleEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_estimate_store() -> ThrottleEstimateStore:
    return MemoryThrottleEstimateStore(items={}, order=[])


@dataclass
class CachedThrottleEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleEstimateStore
    entries: dict[str, ThrottleEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleEstimate]:
        return self.inner.list()


def new_cached_throttle_estimate_store(
    inner: MemoryThrottleEstimateStore,
    ttl: int,
    clock: Clock,
) -> ThrottleEstimateStore:
    return CachedThrottleEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleEstimateQuery:
    """Selects throttle estimates. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleEstimate]) -> list[ThrottleEstimate]:
        matched: list[ThrottleEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_estimates(store: ThrottleEstimateStore, query: ThrottleEstimateQuery) -> list[ThrottleEstimate]:
    return query.apply(store.list())


@dataclass
class ThrottleEstimateView:
    """How screens and exports show a throttle estimate."""

    code: str
    label: str
    ceiling_text: str
    priority: str
    retries: str
    notes: str
    status_label: str


def to_throttle_estimate_view(item: ThrottleEstimate) -> ThrottleEstimateView:
    return ThrottleEstimateView(
        code=item.code,
        label=item.label,
        ceiling_text=format(item.ceiling, ".2f"),
        priority=str(item.priority),
        retries=str(item.retries),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_throttle_estimate_views(items: list[ThrottleEstimate]) -> list[ThrottleEstimateView]:
    views: list[ThrottleEstimateView] = []
    for item in items:
        views.append(to_throttle_estimate_view(item))
    return views


def sum_throttle_estimate_view(view: ThrottleEstimateView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_priority = int(view.priority)
    parsed_retries = int(view.retries)
    return parsed_ceiling + float(parsed_priority) + float(parsed_retries)


@dataclass
class ThrottleEstimateReport:
    """Totals of throttle estimates by label."""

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


def build_throttle_estimate_report(
    title: str,
    items: list[ThrottleEstimate],
    clock: Clock,
) -> ThrottleEstimateReport:
    groups: dict[str, list[ThrottleEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ThrottleEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ThrottleEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ThrottleEstimateDesk:
    """Moves throttle estimates through their life cycle and keeps a journal of what it did."""

    store: ThrottleEstimateStore
    validator: ThrottleEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleEstimateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleEstimateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_throttle_estimate_desk(store: ThrottleEstimateStore, clock: Clock) -> ThrottleEstimateDesk:
    return ThrottleEstimateDesk(
        store=store,
        validator=default_throttle_estimate_validator(),
        clock=clock,
        journal=[],
    )


def throttle_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_throttle_estimate(score: float) -> str:
    """Names the band a throttle estimate score falls in."""
    if score < 22.2:
        return "low"
    if score < 27.7:
        return "critical"
    if score < 76.1:
        return "watch"
    if score < 95.2:
        return "elevated"
    return "high"


def merge_throttle_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_throttle_estimate_code(code: str) -> str:
    """Puts a throttle estimate code in its canonical TE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TE-"):
        return clean
    return f"TE-{clean.replace(' ', '-')}"


def summarize_global_connector_budgets_for_estimate(items: list[GlobalConnectorBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_throttle_estimates_from_budget(items: list[GlobalConnectorBudget]) -> list[ThrottleEstimate]:
    out: list[ThrottleEstimate] = []
    for item in items:
        derived = new_throttle_estimate(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_throttle_estimate(item: ThrottleEstimate) -> str:
    return normalize_adaptive_connector_review_code(item.code)


def summarize_strict_mapping_drafts_for_estimate(items: list[StrictMappingDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_throttle_estimates_from_draft(items: list[StrictMappingDraft]) -> list[ThrottleEstimate]:
    out: list[ThrottleEstimate] = []
    for item in items:
        derived = new_throttle_estimate(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_throttle_estimate(item: ThrottleEstimate) -> float:
    return primary_mapping_rollup_weight(1, True)
