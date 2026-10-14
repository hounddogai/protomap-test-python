"""Regional steward drafts: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.request.default_certification_claim import DefaultCertificationClaim
from acme_data.domains.catalogops.certification.request.scheduled_certification_request import (
    scheduled_certification_request_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalStewardDraftStatus(StrEnum):
    """Where a regional steward draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalStewardDraft:
    """The record of a regional steward draft and its current status."""

    code: str
    title: str
    label: str
    null_ratio: float
    archived: bool
    status: RegionalStewardDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalStewardDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalStewardDraftStatus) -> bool:
        match self.status:
            case RegionalStewardDraftStatus.OPEN:
                return next_ == RegionalStewardDraftStatus.IN_REVIEW or next_ == RegionalStewardDraftStatus.RESOLVED
            case RegionalStewardDraftStatus.IN_REVIEW:
                return next_ == RegionalStewardDraftStatus.RESOLVED or next_ == RegionalStewardDraftStatus.REOPENED
            case RegionalStewardDraftStatus.RESOLVED:
                return next_ == RegionalStewardDraftStatus.REOPENED or next_ == RegionalStewardDraftStatus.ARCHIVED
            case RegionalStewardDraftStatus.REOPENED:
                match next_:
                    case RegionalStewardDraftStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalStewardDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional steward draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> RegionalStewardDraft:
        return RegionalStewardDraft(
            code=self.code,
            title=self.title,
            label=self.label,
            null_ratio=self.null_ratio,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_steward_draft(code: str, title: str) -> RegionalStewardDraft:
    """Starts a regional steward draft in status open."""
    return RegionalStewardDraft(
        code=code,
        title=title,
        label="",
        null_ratio=0.0,
        archived=False,
        status=RegionalStewardDraftStatus.OPEN,
    )


class RegionalStewardDraftRule(Protocol):
    """A rule a regional steward draft must pass. Check returns its problems, or none."""

    def check(self, item: RegionalStewardDraft) -> list[str]: ...


@dataclass
class RegionalStewardDraftCodePrefixRule:
    prefix: str

    def check(self, item: RegionalStewardDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalStewardDraftLabelLengthRule:
    max_length: int

    def check(self, item: RegionalStewardDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalStewardDraftRequiredTitleRule:
    message: str

    def check(self, item: RegionalStewardDraft) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalStewardDraftAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RegionalStewardDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class RegionalStewardDraftValidator:
    """Runs every rule of a regional steward draft."""

    rules: list[RegionalStewardDraftRule]

    def validate(self, item: RegionalStewardDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalStewardDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalStewardDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_steward_draft_validator() -> RegionalStewardDraftValidator:
    return RegionalStewardDraftValidator(
        rules=[RegionalStewardDraftCodePrefixRule(prefix="REF"), RegionalStewardDraftLabelLengthRule(max_length=3600), RegionalStewardDraftRequiredTitleRule(message="regional steward draft needs this field"), RegionalStewardDraftAllowedTitleRule(allowed=["legacy", "pending", "regional"])],
    )


class RegionalStewardDraftStore(Protocol):
    """Keeps regional steward drafts by code."""

    def find(self, code: str) -> RegionalStewardDraft | None: ...

    def save(self, item: RegionalStewardDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalStewardDraft]: ...


@dataclass
class MemoryRegionalStewardDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalStewardDraft]
    order: list[str]

    def find(self, code: str) -> RegionalStewardDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalStewardDraft) -> None:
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

    def list(self) -> list[RegionalStewardDraft]:
        out: list[RegionalStewardDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_steward_draft_store() -> RegionalStewardDraftStore:
    return MemoryRegionalStewardDraftStore(items={}, order=[])


@dataclass
class CachedRegionalStewardDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalStewardDraftStore
    entries: dict[str, RegionalStewardDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalStewardDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalStewardDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalStewardDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalStewardDraft]:
        return self.inner.list()


def new_cached_regional_steward_draft_store(
    inner: MemoryRegionalStewardDraftStore,
    ttl: int,
    clock: Clock,
) -> RegionalStewardDraftStore:
    return CachedRegionalStewardDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalStewardDraftQuery:
    """Selects regional steward drafts. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalStewardDraft) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalStewardDraft]) -> list[RegionalStewardDraft]:
        matched: list[RegionalStewardDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_steward_drafts(
    store: RegionalStewardDraftStore,
    query: RegionalStewardDraftQuery,
) -> list[RegionalStewardDraft]:
    return query.apply(store.list())


class RegionalStewardDraftAdjuster(Protocol):
    """One step of the regional steward draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalStewardDraft, value: float) -> float: ...


@dataclass
class FlaggedRegionalStewardDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalStewardDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRegionalStewardDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalStewardDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalStewardDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalStewardDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalStewardDraftEngine:
    """Runs the regional steward draft steps in order and keeps a trace of each."""

    steps: list[RegionalStewardDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalStewardDraft) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalStewardDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_steward_draft_engine(flags: Registry) -> RegionalStewardDraftEngine:
    return RegionalStewardDraftEngine(
        steps=[FlaggedRegionalStewardDraftAdjuster(flags=flags, flag="regional-steward-draft-pending", percent=2.3), PercentRegionalStewardDraftAdjuster(percent=-6.5), CapRegionalStewardDraftAdjuster(cap=33995.0)],
        trace=[],
        floor=2.2,
        ceiling=17057.4,
    )


@dataclass
class RegionalStewardDraftView:
    """How screens and exports show a regional steward draft."""

    code: str
    title: str
    label: str
    null_ratio_text: str
    archived_text: str
    status_label: str


def to_regional_steward_draft_view(item: RegionalStewardDraft) -> RegionalStewardDraftView:
    return RegionalStewardDraftView(
        code=item.code,
        title=truncate(item.title, 64),
        label=item.label,
        null_ratio_text=format(item.null_ratio, ".2f"),
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_steward_draft_views(items: list[RegionalStewardDraft]) -> list[RegionalStewardDraftView]:
    views: list[RegionalStewardDraftView] = []
    for item in items:
        views.append(to_regional_steward_draft_view(item))
    return views


def sum_regional_steward_draft_view(view: RegionalStewardDraftView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_null_ratio


def regional_steward_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95937.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95937.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_steward_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-steward-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_regional_steward_draft_code(code: str) -> str:
    """Puts a regional steward draft code in its canonical RSD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSD-"):
        return clean
    return f"RSD-{clean.replace(' ', '-')}"


def regional_steward_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_default_certification_claims_for_draft(items: list[DefaultCertificationClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_steward_drafts_from_claim(items: list[DefaultCertificationClaim]) -> list[RegionalStewardDraft]:
    out: list[RegionalStewardDraft] = []
    for item in items:
        derived = new_regional_steward_draft(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_regional_steward_draft(item: RegionalStewardDraft) -> float:
    return scheduled_certification_request_weight(1, True)
