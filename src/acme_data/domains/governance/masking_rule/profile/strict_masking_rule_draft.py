"""Strict masking rule drafts: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.request.adaptive_consent_window import adaptive_consent_window_bucket
from acme_data.domains.governance.consent.request.legacy_consent_review import LegacyConsentReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictMaskingRuleDraftStatus(StrEnum):
    """Where a strict masking rule draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictMaskingRuleDraft:
    """One strict masking rule draft, with what the planners need to act on it."""

    code: str
    title: str
    weight: float
    active: bool
    discount: float
    maximum: float
    duration_minutes: int
    status: StrictMaskingRuleDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMaskingRuleDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictMaskingRuleDraftStatus) -> bool:
        match self.status:
            case StrictMaskingRuleDraftStatus.OPEN:
                return next_ == StrictMaskingRuleDraftStatus.IN_REVIEW
            case StrictMaskingRuleDraftStatus.IN_REVIEW:
                match next_:
                    case StrictMaskingRuleDraftStatus.REOPENED | StrictMaskingRuleDraftStatus.ARCHIVED:
                        return True
                return False
            case StrictMaskingRuleDraftStatus.RESOLVED:
                return next_ == StrictMaskingRuleDraftStatus.ARCHIVED
            case StrictMaskingRuleDraftStatus.REOPENED:
                return next_ == StrictMaskingRuleDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictMaskingRuleDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict masking rule draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict masking rule draft'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.duration_minutes) - self.maximum, 2)

    def copy(self) -> StrictMaskingRuleDraft:
        return StrictMaskingRuleDraft(
            code=self.code,
            title=self.title,
            weight=self.weight,
            active=self.active,
            discount=self.discount,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_masking_rule_draft(code: str, title: str) -> StrictMaskingRuleDraft:
    """Starts a strict masking rule draft in status open."""
    return StrictMaskingRuleDraft(
        code=code,
        title=title,
        weight=0.0,
        active=False,
        discount=0.0,
        maximum=0.0,
        duration_minutes=0,
        status=StrictMaskingRuleDraftStatus.OPEN,
    )


class StrictMaskingRuleDraftRule(Protocol):
    """A rule a strict masking rule draft must pass. Check returns its problems, or none."""

    def check(self, item: StrictMaskingRuleDraft) -> list[str]: ...


@dataclass
class StrictMaskingRuleDraftDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: StrictMaskingRuleDraft) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictMaskingRuleDraftWeightRangeRule:
    min: float
    max: float

    def check(self, item: StrictMaskingRuleDraft) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class StrictMaskingRuleDraftTitleLengthRule:
    max_length: int

    def check(self, item: StrictMaskingRuleDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMaskingRuleDraftCodePrefixRule:
    prefix: str

    def check(self, item: StrictMaskingRuleDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictMaskingRuleDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictMaskingRuleDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class StrictMaskingRuleDraftCodeLengthRule:
    max_length: int

    def check(self, item: StrictMaskingRuleDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMaskingRuleDraftValidator:
    """Runs every rule of a strict masking rule draft."""

    rules: list[StrictMaskingRuleDraftRule]

    def validate(self, item: StrictMaskingRuleDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictMaskingRuleDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMaskingRuleDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_masking_rule_draft_validator() -> StrictMaskingRuleDraftValidator:
    return StrictMaskingRuleDraftValidator(
        rules=[StrictMaskingRuleDraftDurationMinutesRangeRule(min=255, max=1000), StrictMaskingRuleDraftWeightRangeRule(min=4.2, max=2184.4), StrictMaskingRuleDraftTitleLengthRule(max_length=86400), StrictMaskingRuleDraftCodePrefixRule(prefix="ACM"), StrictMaskingRuleDraftAllowedCodeRule(allowed=["pending", "scheduled", "strict"]), StrictMaskingRuleDraftCodeLengthRule(max_length=80)],
    )


class StrictMaskingRuleDraftStore(Protocol):
    """Keeps strict masking rule drafts by code."""

    def find(self, code: str) -> StrictMaskingRuleDraft | None: ...

    def save(self, item: StrictMaskingRuleDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMaskingRuleDraft]: ...


@dataclass
class MemoryStrictMaskingRuleDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMaskingRuleDraft]
    order: list[str]

    def find(self, code: str) -> StrictMaskingRuleDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMaskingRuleDraft) -> None:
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

    def list(self) -> list[StrictMaskingRuleDraft]:
        out: list[StrictMaskingRuleDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_masking_rule_draft_store() -> StrictMaskingRuleDraftStore:
    return MemoryStrictMaskingRuleDraftStore(items={}, order=[])


@dataclass
class CachedStrictMaskingRuleDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMaskingRuleDraftStore
    entries: dict[str, StrictMaskingRuleDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMaskingRuleDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMaskingRuleDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMaskingRuleDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMaskingRuleDraft]:
        return self.inner.list()


def new_cached_strict_masking_rule_draft_store(
    inner: MemoryStrictMaskingRuleDraftStore,
    ttl: int,
    clock: Clock,
) -> StrictMaskingRuleDraftStore:
    return CachedStrictMaskingRuleDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMaskingRuleDraftQuery:
    """Selects strict masking rule drafts. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMaskingRuleDraft) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMaskingRuleDraft]) -> list[StrictMaskingRuleDraft]:
        matched: list[StrictMaskingRuleDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_masking_rule_drafts(
    store: StrictMaskingRuleDraftStore,
    query: StrictMaskingRuleDraftQuery,
) -> list[StrictMaskingRuleDraft]:
    return query.apply(store.list())


@dataclass
class StrictMaskingRuleDraftReport:
    """Totals of strict masking rule drafts by title."""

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


def build_strict_masking_rule_draft_report(
    title: str,
    items: list[StrictMaskingRuleDraft],
    clock: Clock,
) -> StrictMaskingRuleDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return StrictMaskingRuleDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_masking_rule_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13108.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13108.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_strict_masking_rule_draft_code(code: str) -> str:
    """Puts a strict masking rule draft code in its canonical SMRD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMRD-"):
        return clean
    return f"SMRD-{clean.replace(' ', '-')}"


def summarize_legacy_consent_reviews_for_draft(items: list[LegacyConsentReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_strict_masking_rule_drafts_from_review(items: list[LegacyConsentReview]) -> list[StrictMaskingRuleDraft]:
    out: list[StrictMaskingRuleDraft] = []
    for item in items:
        derived = new_strict_masking_rule_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_strict_masking_rule_draft(item: StrictMaskingRuleDraft) -> str:
    return adaptive_consent_window_bucket(item.effective_load())
