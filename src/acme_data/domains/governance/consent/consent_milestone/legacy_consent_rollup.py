"""Legacy consent rollups: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.variance.manual_masking_rule_variance import (
    classify_manual_masking_rule_variance,
)
from acme_data.domains.governance.masking_rule.variance.masking_rule_target import MaskingRuleTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class LegacyConsentRollupStatus(StrEnum):
    """Where a legacy consent rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyConsentRollup:
    """The record of a legacy consent rollup and its current status."""

    code: str
    label: str
    channel: str
    checksum: str
    active: bool
    title: str
    budget: float
    status: LegacyConsentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConsentRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyConsentRollupStatus) -> bool:
        match self.status:
            case LegacyConsentRollupStatus.CREATED:
                return next_ == LegacyConsentRollupStatus.RETIRED
            case LegacyConsentRollupStatus.VALIDATED:
                return next_ == LegacyConsentRollupStatus.RETIRED
            case LegacyConsentRollupStatus.PUBLISHED:
                match next_:
                    case LegacyConsentRollupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyConsentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy consent rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> LegacyConsentRollup:
        return LegacyConsentRollup(
            code=self.code,
            label=self.label,
            channel=self.channel,
            checksum=self.checksum,
            active=self.active,
            title=self.title,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_consent_rollup(code: str, label: str) -> LegacyConsentRollup:
    """Starts a legacy consent rollup in status created."""
    return LegacyConsentRollup(
        code=code,
        label=label,
        channel="",
        checksum="",
        active=False,
        title="",
        budget=0.0,
        status=LegacyConsentRollupStatus.CREATED,
    )


class LegacyConsentRollupRule(Protocol):
    """A rule a legacy consent rollup must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConsentRollup) -> list[str]: ...


@dataclass
class LegacyConsentRollupRequiredLabelRule:
    message: str

    def check(self, item: LegacyConsentRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConsentRollupRequiredCodeRule:
    message: str

    def check(self, item: LegacyConsentRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConsentRollupRequiredChannelRule:
    message: str

    def check(self, item: LegacyConsentRollup) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConsentRollupValidator:
    """Runs every rule of a legacy consent rollup."""

    rules: list[LegacyConsentRollupRule]

    def validate(self, item: LegacyConsentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyConsentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConsentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_consent_rollup_validator() -> LegacyConsentRollupValidator:
    return LegacyConsentRollupValidator(
        rules=[LegacyConsentRollupRequiredLabelRule(message="legacy consent rollup needs a value"), LegacyConsentRollupRequiredCodeRule(message="legacy consent rollup needs an entry"), LegacyConsentRollupRequiredChannelRule(message="legacy consent rollup needs a value")],
    )


class LegacyConsentRollupStore(Protocol):
    """Keeps legacy consent rollups by code."""

    def find(self, code: str) -> LegacyConsentRollup | None: ...

    def save(self, item: LegacyConsentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyConsentRollup]: ...


@dataclass
class MemoryLegacyConsentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyConsentRollup]
    order: list[str]

    def find(self, code: str) -> LegacyConsentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyConsentRollup) -> None:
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

    def list(self) -> list[LegacyConsentRollup]:
        out: list[LegacyConsentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_consent_rollup_store() -> LegacyConsentRollupStore:
    return MemoryLegacyConsentRollupStore(items={}, order=[])


@dataclass
class CachedLegacyConsentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyConsentRollupStore
    entries: dict[str, LegacyConsentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyConsentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyConsentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyConsentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyConsentRollup]:
        return self.inner.list()


def new_cached_legacy_consent_rollup_store(
    inner: MemoryLegacyConsentRollupStore,
    ttl: int,
    clock: Clock,
) -> LegacyConsentRollupStore:
    return CachedLegacyConsentRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyConsentRollupQuery:
    """Selects legacy consent rollups. Empty fields match all."""

    channel: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyConsentRollup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyConsentRollup]) -> list[LegacyConsentRollup]:
        matched: list[LegacyConsentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_consent_rollups(
    store: LegacyConsentRollupStore,
    query: LegacyConsentRollupQuery,
) -> list[LegacyConsentRollup]:
    return query.apply(store.list())


@dataclass
class LegacyConsentRollupView:
    """How screens and exports show a legacy consent rollup."""

    code_text: str
    label_text: str
    channel: str
    checksum: str
    active: str
    title: str
    budget: str
    status_label: str


def to_legacy_consent_rollup_view(item: LegacyConsentRollup) -> LegacyConsentRollupView:
    return LegacyConsentRollupView(
        code_text=item.code,
        label_text=truncate(item.label, 120),
        channel=truncate(item.channel, 120),
        checksum=item.checksum,
        active=f"{item.active}",
        title=item.title,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_consent_rollup_views(items: list[LegacyConsentRollup]) -> list[LegacyConsentRollupView]:
    views: list[LegacyConsentRollupView] = []
    for item in items:
        views.append(to_legacy_consent_rollup_view(item))
    return views


def sum_legacy_consent_rollup_view(view: LegacyConsentRollupView) -> float:
    parsed_budget = float(view.budget)
    return parsed_budget


def legacy_consent_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99503.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99503.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_consent_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_legacy_consent_rollup_code(code: str) -> str:
    """Puts a legacy consent rollup code in its canonical LCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCR-"):
        return clean
    return f"LCR-{clean.replace(' ', '-')}"


def summarize_masking_rule_targets_for_rollup(items: list[MaskingRuleTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_legacy_consent_rollups_from_target(items: list[MaskingRuleTarget]) -> list[LegacyConsentRollup]:
    out: list[LegacyConsentRollup] = []
    for item in items:
        derived = new_legacy_consent_rollup(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_legacy_consent_rollup(item: LegacyConsentRollup) -> str:
    return classify_manual_masking_rule_variance(item.measured_value())
