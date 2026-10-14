"""Manual quarantine preferences: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.ledger.legacy_profile_checkpoint import legacy_profile_checkpoint_weight
from acme_data.domains.quality.profile.ledger.profile_draft import ProfileDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualQuarantinePreferenceStatus(StrEnum):
    """Where a manual quarantine preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualQuarantinePreference:
    """A manual quarantine preference as the quarantine team keeps it."""

    code: str
    label: str
    tags: list[str]
    currency: str
    description: str
    segment: str
    starts_at: int
    country: str
    discount: float
    model_id: str
    status: ManualQuarantinePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQuarantinePreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualQuarantinePreferenceStatus) -> bool:
        match self.status:
            case ManualQuarantinePreferenceStatus.PROPOSED:
                return next_ == ManualQuarantinePreferenceStatus.REJECTED or next_ == ManualQuarantinePreferenceStatus.WITHDRAWN
            case ManualQuarantinePreferenceStatus.APPROVED:
                return next_ == ManualQuarantinePreferenceStatus.WITHDRAWN
            case ManualQuarantinePreferenceStatus.REJECTED:
                return next_ == ManualQuarantinePreferenceStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualQuarantinePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual quarantine preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'manual quarantine preference'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.starts_at) + self.discount, 2)

    def copy(self) -> ManualQuarantinePreference:
        return ManualQuarantinePreference(
            code=self.code,
            label=self.label,
            tags=self.tags,
            currency=self.currency,
            description=self.description,
            segment=self.segment,
            starts_at=self.starts_at,
            country=self.country,
            discount=self.discount,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_quarantine_preference(code: str, label: str) -> ManualQuarantinePreference:
    """Starts a manual quarantine preference in status proposed."""
    return ManualQuarantinePreference(
        code=code,
        label=label,
        tags=[],
        currency="",
        description="",
        segment="",
        starts_at=0,
        country="",
        discount=0.0,
        model_id="",
        status=ManualQuarantinePreferenceStatus.PROPOSED,
    )


class ManualQuarantinePreferenceRule(Protocol):
    """A rule a manual quarantine preference must pass. Check returns its problems, or none."""

    def check(self, item: ManualQuarantinePreference) -> list[str]: ...


@dataclass
class ManualQuarantinePreferenceRequiredCurrencyRule:
    message: str

    def check(self, item: ManualQuarantinePreference) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQuarantinePreferenceLabelLengthRule:
    max_length: int

    def check(self, item: ManualQuarantinePreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQuarantinePreferenceCodePrefixRule:
    prefix: str

    def check(self, item: ManualQuarantinePreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualQuarantinePreferenceCodeLengthRule:
    max_length: int

    def check(self, item: ManualQuarantinePreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQuarantinePreferenceValidator:
    """Runs every rule of a manual quarantine preference."""

    rules: list[ManualQuarantinePreferenceRule]

    def validate(self, item: ManualQuarantinePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualQuarantinePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQuarantinePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_quarantine_preference_validator() -> ManualQuarantinePreferenceValidator:
    return ManualQuarantinePreferenceValidator(
        rules=[ManualQuarantinePreferenceRequiredCurrencyRule(message="manual quarantine preference needs an entry"), ManualQuarantinePreferenceLabelLengthRule(max_length=16), ManualQuarantinePreferenceCodePrefixRule(prefix="ACM"), ManualQuarantinePreferenceCodeLengthRule(max_length=120)],
    )


@dataclass
class ManualQuarantinePreferenceReport:
    """Totals of manual quarantine preferences by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_manual_quarantine_preference_report(
    title: str,
    items: list[ManualQuarantinePreference],
    clock: Clock,
) -> ManualQuarantinePreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualQuarantinePreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_manual_quarantine_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-quarantine-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_manual_quarantine_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_quarantine_preference(score: float) -> str:
    """Names the band a manual quarantine preference score falls in."""
    if score < 8.2:
        return "low"
    if score < 28.8:
        return "ok"
    if score < 39.6:
        return "minimal"
    if score < 65.9:
        return "watch"
    return "high"


def manual_quarantine_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_profile_drafts_for_preference(items: list[ProfileDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_manual_quarantine_preferences_from_draft(items: list[ProfileDraft]) -> list[ManualQuarantinePreference]:
    out: list[ManualQuarantinePreference] = []
    for item in items:
        derived = new_manual_quarantine_preference(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_manual_quarantine_preference(item: ManualQuarantinePreference) -> float:
    return legacy_profile_checkpoint_weight(7, True)
