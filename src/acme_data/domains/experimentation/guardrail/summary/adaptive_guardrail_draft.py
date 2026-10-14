"""Adaptive guardrail drafts: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.agreement.adaptive_analysis_threshold import (
    adaptive_analysis_threshold_weight,
)
from acme_data.domains.experimentation.analysis.agreement.tiered_analysis_agreement import TieredAnalysisAgreement
from acme_data.domains.experimentation.exposure.variance.batched_exposure_record import BatchedExposureRecord
from acme_data.domains.experimentation.exposure.variance.weighted_exposure_variance import (
    weighted_exposure_variance_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AdaptiveGuardrailDraftStatus(StrEnum):
    """Where a adaptive guardrail draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveGuardrailDraft:
    """One adaptive guardrail draft, with what the planners need to act on it."""

    code: str
    label: str
    visible: bool
    maximum: float
    drift: float
    duration_minutes: int
    grace_days: int
    rate: float
    status: AdaptiveGuardrailDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGuardrailDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGuardrailDraftStatus) -> bool:
        match self.status:
            case AdaptiveGuardrailDraftStatus.OPEN:
                return next_ == AdaptiveGuardrailDraftStatus.RESOLVED or next_ == AdaptiveGuardrailDraftStatus.ARCHIVED
            case AdaptiveGuardrailDraftStatus.IN_REVIEW:
                return next_ == AdaptiveGuardrailDraftStatus.RESOLVED or next_ == AdaptiveGuardrailDraftStatus.ARCHIVED
            case AdaptiveGuardrailDraftStatus.RESOLVED:
                return next_ == AdaptiveGuardrailDraftStatus.REOPENED or next_ == AdaptiveGuardrailDraftStatus.ARCHIVED
            case AdaptiveGuardrailDraftStatus.REOPENED:
                return next_ == AdaptiveGuardrailDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveGuardrailDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive guardrail draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.duration_minutes) * self.maximum, 2)

    def copy(self) -> AdaptiveGuardrailDraft:
        return AdaptiveGuardrailDraft(
            code=self.code,
            label=self.label,
            visible=self.visible,
            maximum=self.maximum,
            drift=self.drift,
            duration_minutes=self.duration_minutes,
            grace_days=self.grace_days,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_guardrail_draft(code: str, label: str) -> AdaptiveGuardrailDraft:
    """Starts a adaptive guardrail draft in status open."""
    return AdaptiveGuardrailDraft(
        code=code,
        label=label,
        visible=False,
        maximum=0.0,
        drift=0.0,
        duration_minutes=0,
        grace_days=0,
        rate=0.0,
        status=AdaptiveGuardrailDraftStatus.OPEN,
    )


class AdaptiveGuardrailDraftRule(Protocol):
    """A rule a adaptive guardrail draft must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveGuardrailDraft) -> list[str]: ...


@dataclass
class AdaptiveGuardrailDraftMaximumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveGuardrailDraft) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveGuardrailDraftAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AdaptiveGuardrailDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class AdaptiveGuardrailDraftDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveGuardrailDraft) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveGuardrailDraftValidator:
    """Runs every rule of a adaptive guardrail draft."""

    rules: list[AdaptiveGuardrailDraftRule]

    def validate(self, item: AdaptiveGuardrailDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveGuardrailDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveGuardrailDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_guardrail_draft_validator() -> AdaptiveGuardrailDraftValidator:
    return AdaptiveGuardrailDraftValidator(
        rules=[AdaptiveGuardrailDraftMaximumRangeRule(min=3.2, max=2097.6), AdaptiveGuardrailDraftAllowedLabelRule(allowed=["manual", "rolling"]), AdaptiveGuardrailDraftDurationMinutesRangeRule(min=32, max=1000)],
    )


class AdaptiveGuardrailDraftStore(Protocol):
    """Keeps adaptive guardrail drafts by code."""

    def find(self, code: str) -> AdaptiveGuardrailDraft | None: ...

    def save(self, item: AdaptiveGuardrailDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveGuardrailDraft]: ...


@dataclass
class MemoryAdaptiveGuardrailDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveGuardrailDraft]
    order: list[str]

    def find(self, code: str) -> AdaptiveGuardrailDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveGuardrailDraft) -> None:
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

    def list(self) -> list[AdaptiveGuardrailDraft]:
        out: list[AdaptiveGuardrailDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_guardrail_draft_store() -> AdaptiveGuardrailDraftStore:
    return MemoryAdaptiveGuardrailDraftStore(items={}, order=[])


@dataclass
class CachedAdaptiveGuardrailDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveGuardrailDraftStore
    entries: dict[str, AdaptiveGuardrailDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveGuardrailDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveGuardrailDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveGuardrailDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveGuardrailDraft]:
        return self.inner.list()


def new_cached_adaptive_guardrail_draft_store(
    inner: MemoryAdaptiveGuardrailDraftStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveGuardrailDraftStore:
    return CachedAdaptiveGuardrailDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveGuardrailDraftQuery:
    """Selects adaptive guardrail drafts. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveGuardrailDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveGuardrailDraft]) -> list[AdaptiveGuardrailDraft]:
        matched: list[AdaptiveGuardrailDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_guardrail_drafts(
    store: AdaptiveGuardrailDraftStore,
    query: AdaptiveGuardrailDraftQuery,
) -> list[AdaptiveGuardrailDraft]:
    return query.apply(store.list())


@dataclass
class AdaptiveGuardrailDraftCoordinator:
    """Moves adaptive guardrail drafts through their life cycle and keeps a journal of what it did."""

    store: AdaptiveGuardrailDraftStore
    validator: AdaptiveGuardrailDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive guardrail draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveGuardrailDraftStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive guardrail draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveGuardrailDraftStatus.ARCHIVED)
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


def new_adaptive_guardrail_draft_coordinator(
    store: AdaptiveGuardrailDraftStore,
    clock: Clock,
) -> AdaptiveGuardrailDraftCoordinator:
    return AdaptiveGuardrailDraftCoordinator(
        store=store,
        validator=default_adaptive_guardrail_draft_validator(),
        clock=clock,
        journal=[],
    )


def classify_adaptive_guardrail_draft(score: float) -> str:
    """Names the band a adaptive guardrail draft score falls in."""
    if score < 2.6:
        return "minimal"
    if score < 43.6:
        return "ok"
    if score < 55.4:
        return "elevated"
    if score < 99.8:
        return "low"
    return "high"


def normalize_adaptive_guardrail_draft_code(code: str) -> str:
    """Puts a adaptive guardrail draft code in its canonical AGD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AGD-"):
        return clean
    return f"AGD-{clean.replace(' ', '-')}"


def adaptive_guardrail_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_batched_exposure_records_for_draft(items: list[BatchedExposureRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_adaptive_guardrail_drafts_from_record(
    items: list[BatchedExposureRecord],
) -> list[AdaptiveGuardrailDraft]:
    out: list[AdaptiveGuardrailDraft] = []
    for item in items:
        derived = new_adaptive_guardrail_draft(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_adaptive_guardrail_draft(item: AdaptiveGuardrailDraft) -> str:
    return weighted_exposure_variance_bucket(item.weighted_load())


def summarize_tiered_analysis_agreements_for_draft(items: list[TieredAnalysisAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_adaptive_guardrail_drafts_from_agreement(
    items: list[TieredAnalysisAgreement],
) -> list[AdaptiveGuardrailDraft]:
    out: list[AdaptiveGuardrailDraft] = []
    for item in items:
        derived = new_adaptive_guardrail_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_adaptive_guardrail_draft(item: AdaptiveGuardrailDraft) -> float:
    return adaptive_analysis_threshold_weight(1, True)
