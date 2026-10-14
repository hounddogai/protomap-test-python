"""Capped mapping profiles: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.forecast.adaptive_backfill_summary import AdaptiveBackfillSummary
from acme_data.domains.ingestion.backfill.forecast.primary_backfill_notice import primary_backfill_notice_bucket
from acme_data.domains.ingestion.sync_run.quota.fallback_sync_run_review import classify_fallback_sync_run_review
from acme_data.domains.ingestion.sync_run.quota.sync_run_policy import SyncRunPolicy
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedMappingProfileStatus(StrEnum):
    """Where a capped mapping profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedMappingProfile:
    """The record of a capped mapping profile and its current status."""

    code: str
    title: str
    active: bool
    row_count: int
    threshold: float
    job_id: str
    notes: str
    status: CappedMappingProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMappingProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedMappingProfileStatus) -> bool:
        match self.status:
            case CappedMappingProfileStatus.PROPOSED:
                return next_ == CappedMappingProfileStatus.APPROVED
            case CappedMappingProfileStatus.APPROVED:
                return next_ == CappedMappingProfileStatus.REJECTED or next_ == CappedMappingProfileStatus.WITHDRAWN
            case CappedMappingProfileStatus.REJECTED:
                match next_:
                    case CappedMappingProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedMappingProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped mapping profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(self.threshold + float(self.row_count), 2)

    def copy(self) -> CappedMappingProfile:
        return CappedMappingProfile(
            code=self.code,
            title=self.title,
            active=self.active,
            row_count=self.row_count,
            threshold=self.threshold,
            job_id=self.job_id,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_mapping_profile(code: str, title: str) -> CappedMappingProfile:
    """Starts a capped mapping profile in status proposed."""
    return CappedMappingProfile(
        code=code,
        title=title,
        active=False,
        row_count=0,
        threshold=0.0,
        job_id="",
        notes="",
        status=CappedMappingProfileStatus.PROPOSED,
    )


class CappedMappingProfileRule(Protocol):
    """A rule a capped mapping profile must pass. Check returns its problems, or none."""

    def check(self, item: CappedMappingProfile) -> list[str]: ...


@dataclass
class CappedMappingProfileCodePrefixRule:
    prefix: str

    def check(self, item: CappedMappingProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedMappingProfileRequiredCodeRule:
    message: str

    def check(self, item: CappedMappingProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMappingProfileRequiredTitleRule:
    message: str

    def check(self, item: CappedMappingProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMappingProfileNotesLengthRule:
    max_length: int

    def check(self, item: CappedMappingProfile) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMappingProfileValidator:
    """Runs every rule of a capped mapping profile."""

    rules: list[CappedMappingProfileRule]

    def validate(self, item: CappedMappingProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedMappingProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMappingProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_mapping_profile_validator() -> CappedMappingProfileValidator:
    return CappedMappingProfileValidator(
        rules=[CappedMappingProfileCodePrefixRule(prefix="OPS"), CappedMappingProfileRequiredCodeRule(message="capped mapping profile needs an entry"), CappedMappingProfileRequiredTitleRule(message="capped mapping profile needs a value"), CappedMappingProfileNotesLengthRule(max_length=86400)],
    )


class CappedMappingProfileStep(Protocol):
    """One step of the capped mapping profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedMappingProfile, value: float) -> float: ...


@dataclass
class TitleCappedMappingProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CappedMappingProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedMappingProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedMappingProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedMappingProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedMappingProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedMappingProfileEngine:
    """Runs the capped mapping profile steps in order and keeps a trace of each."""

    steps: list[CappedMappingProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedMappingProfile) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[CappedMappingProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_mapping_profile_engine() -> CappedMappingProfileEngine:
    return CappedMappingProfileEngine(
        steps=[TitleCappedMappingProfileAdjuster(factors={"online": 1.01, "retail": 0.75}), TieredCappedMappingProfileAdjuster(bounds=[2669.0, 5189.0, 5803.0, 9667.0], rates=[1.06, 0.84, 0.98, 1.15]), MinimumCappedMappingProfileAdjuster(minimum=40.0)],
        trace=[],
        floor=3.9,
        ceiling=10301.0,
    )


@dataclass
class CappedMappingProfileView:
    """How screens and exports show a capped mapping profile."""

    code_text: str
    title: str
    active_text: str
    row_count: str
    threshold: str
    job_id: str
    notes: str
    status_label: str


def to_capped_mapping_profile_view(item: CappedMappingProfile) -> CappedMappingProfileView:
    return CappedMappingProfileView(
        code_text=item.code,
        title=truncate(item.title, 80),
        active_text=f"{item.active}",
        row_count=str(item.row_count),
        threshold=format(item.threshold, ".2f"),
        job_id=item.job_id,
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_capped_mapping_profile_views(items: list[CappedMappingProfile]) -> list[CappedMappingProfileView]:
    views: list[CappedMappingProfileView] = []
    for item in items:
        views.append(to_capped_mapping_profile_view(item))
    return views


def sum_capped_mapping_profile_view(view: CappedMappingProfileView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_threshold = float(view.threshold)
    return float(parsed_row_count) + parsed_threshold


def classify_capped_mapping_profile(score: float) -> str:
    """Names the band a capped mapping profile score falls in."""
    if score < 29.3:
        return "high"
    if score < 38.6:
        return "minimal"
    if score < 91.0:
        return "medium"
    if score < 92.1:
        return "watch"
    return "critical"


def capped_mapping_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_capped_mapping_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-mapping-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_sync_run_policies_for_profile(items: list[SyncRunPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_capped_mapping_profiles_from_policy(items: list[SyncRunPolicy]) -> list[CappedMappingProfile]:
    out: list[CappedMappingProfile] = []
    for item in items:
        derived = new_capped_mapping_profile(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_capped_mapping_profile(item: CappedMappingProfile) -> str:
    return classify_fallback_sync_run_review(item.weighted_load())


def summarize_adaptive_backfill_summaries_for_profile(items: list[AdaptiveBackfillSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_capped_mapping_profiles_from_summary(items: list[AdaptiveBackfillSummary]) -> list[CappedMappingProfile]:
    out: list[CappedMappingProfile] = []
    for item in items:
        derived = new_capped_mapping_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_capped_mapping_profile(item: CappedMappingProfile) -> str:
    return primary_backfill_notice_bucket(item.weighted_load())
