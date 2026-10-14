"""Profile drafts: the record, its validation rules, stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.agreement.legacy_check_run_override import (
    LegacyCheckRunOverride,
    normalize_legacy_check_run_override_code,
)
from acme_data.domains.quality.rule_set.manifests.global_rule_set_target import global_rule_set_target_bucket
from acme_data.domains.quality.rule_set.manifests.primary_rule_set_bundle import PrimaryRuleSetBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileDraftStatus(StrEnum):
    """Where a profile draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileDraft:
    """One profile draft, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    ceiling: float
    pinned: bool
    ends_at: int
    currency: str
    ratio: float
    maximum: float
    status: ProfileDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileDraftStatus) -> bool:
        match self.status:
            case ProfileDraftStatus.NEW:
                match next_:
                    case ProfileDraftStatus.DONE:
                        return True
                return False
            case ProfileDraftStatus.QUEUED:
                return next_ == ProfileDraftStatus.DONE or next_ == ProfileDraftStatus.FAILED
            case ProfileDraftStatus.RUNNING:
                match next_:
                    case ProfileDraftStatus.DONE:
                        return True
                return False
            case ProfileDraftStatus.DONE:
                return next_ == ProfileDraftStatus.FAILED
        return False

    def move_to(self, next_: ProfileDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(self.maximum * self.ceiling, 2)

    def copy(self) -> ProfileDraft:
        return ProfileDraft(
            code=self.code,
            label=self.label,
            version=self.version,
            ceiling=self.ceiling,
            pinned=self.pinned,
            ends_at=self.ends_at,
            currency=self.currency,
            ratio=self.ratio,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_profile_draft(code: str, label: str) -> ProfileDraft:
    """Starts a profile draft in status new."""
    return ProfileDraft(
        code=code,
        label=label,
        version=0,
        ceiling=0.0,
        pinned=False,
        ends_at=0,
        currency="",
        ratio=0.0,
        maximum=0.0,
        status=ProfileDraftStatus.NEW,
    )


class ProfileDraftRule(Protocol):
    """A rule a profile draft must pass. Check returns its problems, or none."""

    def check(self, item: ProfileDraft) -> list[str]: ...


@dataclass
class ProfileDraftPinnedGuardRule:
    limit: int

    def check(self, item: ProfileDraft) -> list[str]:
        if item.pinned and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ProfileDraftRequiredCodeRule:
    message: str

    def check(self, item: ProfileDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileDraftRatioRangeRule:
    min: float
    max: float

    def check(self, item: ProfileDraft) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ProfileDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ProfileDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ProfileDraftCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ProfileDraft) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileDraftValidator:
    """Runs every rule of a profile draft."""

    rules: list[ProfileDraftRule]

    def validate(self, item: ProfileDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_draft_validator() -> ProfileDraftValidator:
    return ProfileDraftValidator(
        rules=[ProfileDraftPinnedGuardRule(limit=120), ProfileDraftRequiredCodeRule(message="profile draft needs an entry"), ProfileDraftRatioRangeRule(min=3.4, max=3571.5), ProfileDraftAllowedCodeRule(allowed=["scheduled", "adaptive", "pending"]), ProfileDraftCeilingRangeRule(min=3.2, max=2330.0)],
    )


class ProfileDraftStore(Protocol):
    """Keeps profile drafts by code."""

    def find(self, code: str) -> ProfileDraft | None: ...

    def save(self, item: ProfileDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileDraft]: ...


@dataclass
class MemoryProfileDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileDraft]
    order: list[str]

    def find(self, code: str) -> ProfileDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileDraft) -> None:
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

    def list(self) -> list[ProfileDraft]:
        out: list[ProfileDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_draft_store() -> ProfileDraftStore:
    return MemoryProfileDraftStore(items={}, order=[])


@dataclass
class CachedProfileDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileDraftStore
    entries: dict[str, ProfileDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileDraft]:
        return self.inner.list()


def new_cached_profile_draft_store(inner: MemoryProfileDraftStore, ttl: int, clock: Clock) -> ProfileDraftStore:
    return CachedProfileDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileDraftQuery:
    """Selects profile drafts. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileDraft]) -> list[ProfileDraft]:
        matched: list[ProfileDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_drafts(store: ProfileDraftStore, query: ProfileDraftQuery) -> list[ProfileDraft]:
    return query.apply(store.list())


class ProfileDraftAdjuster(Protocol):
    """One step of the profile draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileDraft, value: float) -> float: ...


@dataclass
class RoundingProfileDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapProfileDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedProfileDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelProfileDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ProfileDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ProfileDraftEngine:
    """Runs the profile draft steps in order and keeps a trace of each."""

    steps: list[ProfileDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ProfileDraft) -> float:
        current = item.adjusted_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_profile_draft_engine(flags: Registry) -> ProfileDraftEngine:
    return ProfileDraftEngine(
        steps=[RoundingProfileDraftAdjuster(step=0.25), CapProfileDraftAdjuster(cap=12880.0), FlaggedProfileDraftAdjuster(flags=flags, flag="profile-draft-legacy", percent=-8.8), LabelProfileDraftAdjuster(factors={"south": 1.11, "north": 1.02})],
        trace=[],
        floor=1.8,
        ceiling=29370.7,
    )


@dataclass
class ProfileDraftView:
    """How screens and exports show a profile draft."""

    code_text: str
    label_text: str
    version_text: str
    ceiling: str
    pinned_text: str
    ends_at_text: str
    currency: str
    ratio_text: str
    maximum: str
    status_label: str


def to_profile_draft_view(item: ProfileDraft) -> ProfileDraftView:
    return ProfileDraftView(
        code_text=truncate(item.code, 64),
        label_text=item.label,
        version_text=str(item.version),
        ceiling=format(item.ceiling, ".2f"),
        pinned_text=f"{item.pinned}",
        ends_at_text=str(item.ends_at),
        currency=item.currency,
        ratio_text=format(item.ratio, ".2f"),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_profile_draft_views(items: list[ProfileDraft]) -> list[ProfileDraftView]:
    views: list[ProfileDraftView] = []
    for item in items:
        views.append(to_profile_draft_view(item))
    return views


def sum_profile_draft_view(view: ProfileDraftView) -> float:
    parsed_version = int(view.version_text)
    parsed_ceiling = float(view.ceiling)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_version) + parsed_ceiling + float(parsed_ends_at)


@dataclass
class ProfileDraftReport:
    """Totals of profile drafts by label."""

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


def build_profile_draft_report(title: str, items: list[ProfileDraft], clock: Clock) -> ProfileDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return ProfileDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def profile_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87828.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87828.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_profile_draft_code(code: str) -> str:
    """Puts a profile draft code in its canonical PD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PD-"):
        return clean
    return f"PD-{clean.replace(' ', '-')}"


def profile_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_legacy_check_run_overrides_for_draft(items: list[LegacyCheckRunOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_profile_drafts_from_override(items: list[LegacyCheckRunOverride]) -> list[ProfileDraft]:
    out: list[ProfileDraft] = []
    for item in items:
        derived = new_profile_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_profile_draft(item: ProfileDraft) -> str:
    return normalize_legacy_check_run_override_code(item.code)


def summarize_primary_rule_set_bundles_for_draft(items: list[PrimaryRuleSetBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_profile_drafts_from_bundle(items: list[PrimaryRuleSetBundle]) -> list[ProfileDraft]:
    out: list[ProfileDraft] = []
    for item in items:
        derived = new_profile_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_profile_draft(item: ProfileDraft) -> str:
    return global_rule_set_target_bucket(item.adjusted_total())
