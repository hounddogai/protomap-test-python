"""Seasonal profile drafts: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.segment.lenient_check_run_assignment import (
    LenientCheckRunAssignment,
    lenient_check_run_assignment_weight,
)
from acme_data.domains.quality.profile.audit.pending_profile_rollup import classify_pending_profile_rollup
from acme_data.domains.quality.profile.audit.profile_quota import ProfileQuota
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalProfileDraftStatus(StrEnum):
    """Where a seasonal profile draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalProfileDraft:
    """One seasonal profile draft, with what the planners need to act on it."""

    code: str
    title: str
    revision: int
    batch_size: int
    priority: int
    timezone: str
    status: SeasonalProfileDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalProfileDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalProfileDraftStatus) -> bool:
        match self.status:
            case SeasonalProfileDraftStatus.CREATED:
                match next_:
                    case SeasonalProfileDraftStatus.PUBLISHED | SeasonalProfileDraftStatus.RETIRED:
                        return True
                return False
            case SeasonalProfileDraftStatus.VALIDATED:
                return next_ == SeasonalProfileDraftStatus.PUBLISHED or next_ == SeasonalProfileDraftStatus.RETIRED
            case SeasonalProfileDraftStatus.PUBLISHED:
                match next_:
                    case SeasonalProfileDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalProfileDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal profile draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_total(self) -> float:
        return round(float(self.revision) * float(self.batch_size), 2)

    def copy(self) -> SeasonalProfileDraft:
        return SeasonalProfileDraft(
            code=self.code,
            title=self.title,
            revision=self.revision,
            batch_size=self.batch_size,
            priority=self.priority,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_profile_draft(code: str, title: str) -> SeasonalProfileDraft:
    """Starts a seasonal profile draft in status created."""
    return SeasonalProfileDraft(
        code=code,
        title=title,
        revision=0,
        batch_size=0,
        priority=0,
        timezone="",
        status=SeasonalProfileDraftStatus.CREATED,
    )


class SeasonalProfileDraftRule(Protocol):
    """A rule a seasonal profile draft must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalProfileDraft) -> list[str]: ...


@dataclass
class SeasonalProfileDraftCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalProfileDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalProfileDraftRevisionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalProfileDraft) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalProfileDraftPriorityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalProfileDraft) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalProfileDraftCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalProfileDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalProfileDraftRequiredTimezoneRule:
    message: str

    def check(self, item: SeasonalProfileDraft) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalProfileDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalProfileDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class SeasonalProfileDraftValidator:
    """Runs every rule of a seasonal profile draft."""

    rules: list[SeasonalProfileDraftRule]

    def validate(self, item: SeasonalProfileDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalProfileDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalProfileDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_profile_draft_validator() -> SeasonalProfileDraftValidator:
    return SeasonalProfileDraftValidator(
        rules=[SeasonalProfileDraftCodeLengthRule(max_length=1000), SeasonalProfileDraftRevisionRangeRule(min=120, max=255), SeasonalProfileDraftPriorityRangeRule(min=80, max=1000), SeasonalProfileDraftCodePrefixRule(prefix="ACM"), SeasonalProfileDraftRequiredTimezoneRule(message="seasonal profile draft needs this field"), SeasonalProfileDraftAllowedCodeRule(allowed=["legacy", "regional"])],
    )


class SeasonalProfileDraftModifier(Protocol):
    """One step of the seasonal profile draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalProfileDraft, value: float) -> float: ...


@dataclass
class TieredSeasonalProfileDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalProfileDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalProfileDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalProfileDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSeasonalProfileDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalProfileDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalProfileDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalProfileDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalProfileDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalProfileDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalProfileDraftEngine:
    """Runs the seasonal profile draft steps in order and keeps a trace of each."""

    steps: list[SeasonalProfileDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalProfileDraft) -> float:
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

    def evaluate_all(self, items: list[SeasonalProfileDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_profile_draft_engine(flags: Registry) -> SeasonalProfileDraftEngine:
    return SeasonalProfileDraftEngine(
        steps=[TieredSeasonalProfileDraftAdjuster(bounds=[1042.0, 2819.0, 3166.0], rates=[0.93, 0.99, 1.06]), MinimumSeasonalProfileDraftAdjuster(minimum=13.7), PercentSeasonalProfileDraftAdjuster(percent=18.9), CapSeasonalProfileDraftAdjuster(cap=42077.0), FlaggedSeasonalProfileDraftAdjuster(flags=flags, flag="seasonal-profile-draft-batched", percent=-5.9)],
        trace=[],
        floor=1.0,
        ceiling=31791.5,
    )


@dataclass
class SeasonalProfileDraftView:
    """How screens and exports show a seasonal profile draft."""

    code_text: str
    title: str
    revision: str
    batch_size: str
    priority: str
    timezone: str
    status_label: str


def to_seasonal_profile_draft_view(item: SeasonalProfileDraft) -> SeasonalProfileDraftView:
    return SeasonalProfileDraftView(
        code_text=truncate(item.code, 120),
        title=item.title,
        revision=str(item.revision),
        batch_size=str(item.batch_size),
        priority=str(item.priority),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_profile_draft_views(items: list[SeasonalProfileDraft]) -> list[SeasonalProfileDraftView]:
    views: list[SeasonalProfileDraftView] = []
    for item in items:
        views.append(to_seasonal_profile_draft_view(item))
    return views


def sum_seasonal_profile_draft_view(view: SeasonalProfileDraftView) -> float:
    parsed_revision = int(view.revision)
    parsed_batch_size = int(view.batch_size)
    parsed_priority = int(view.priority)
    return float(parsed_revision) + float(parsed_batch_size) + float(parsed_priority)


def probe_seasonal_profile_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-profile-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_profile_draft_code(code: str) -> str:
    """Puts a seasonal profile draft code in its canonical SPD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPD-"):
        return clean
    return f"SPD-{clean.replace(' ', '-')}"


def classify_seasonal_profile_draft(score: float) -> str:
    """Names the band a seasonal profile draft score falls in."""
    if score < 16.3:
        return "minimal"
    if score < 97.8:
        return "high"
    return "low"


def seasonal_profile_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_profile_quotas_for_draft(items: list[ProfileQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_seasonal_profile_drafts_from_quota(items: list[ProfileQuota]) -> list[SeasonalProfileDraft]:
    out: list[SeasonalProfileDraft] = []
    for item in items:
        derived = new_seasonal_profile_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_seasonal_profile_draft(item: SeasonalProfileDraft) -> str:
    return classify_pending_profile_rollup(item.adjusted_total())


def summarize_lenient_check_run_assignments_for_draft(items: list[LenientCheckRunAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_seasonal_profile_drafts_from_assignment(
    items: list[LenientCheckRunAssignment],
) -> list[SeasonalProfileDraft]:
    out: list[SeasonalProfileDraft] = []
    for item in items:
        derived = new_seasonal_profile_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_seasonal_profile_draft(item: SeasonalProfileDraft) -> float:
    return lenient_check_run_assignment_weight(5, True)
