"""Adaptive access request preferences: the record, its validation rules, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.rule.capped_audit_digest import normalize_capped_audit_digest_code
from acme_data.domains.governance.audit.rule.primary_audit_plan import PrimaryAuditPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveAccessRequestPreferenceStatus(StrEnum):
    """Where a adaptive access request preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveAccessRequestPreference:
    """One adaptive access request preference, with what the planners need to act on it."""

    code: str
    name: str
    segment: str
    tags: list[str]
    owner_team: str
    job_id: str
    budget: float
    status: AdaptiveAccessRequestPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAccessRequestPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAccessRequestPreferenceStatus) -> bool:
        match self.status:
            case AdaptiveAccessRequestPreferenceStatus.REQUESTED:
                match next_:
                    case AdaptiveAccessRequestPreferenceStatus.GRANTED | AdaptiveAccessRequestPreferenceStatus.EXPIRED:
                        return True
                return False
            case AdaptiveAccessRequestPreferenceStatus.GRANTED:
                return next_ == AdaptiveAccessRequestPreferenceStatus.EXPIRED
            case AdaptiveAccessRequestPreferenceStatus.REVOKED:
                match next_:
                    case AdaptiveAccessRequestPreferenceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveAccessRequestPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive access request preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> AdaptiveAccessRequestPreference:
        return AdaptiveAccessRequestPreference(
            code=self.code,
            name=self.name,
            segment=self.segment,
            tags=self.tags,
            owner_team=self.owner_team,
            job_id=self.job_id,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_access_request_preference(code: str, name: str) -> AdaptiveAccessRequestPreference:
    """Starts a adaptive access request preference in status requested."""
    return AdaptiveAccessRequestPreference(
        code=code,
        name=name,
        segment="",
        tags=[],
        owner_team="",
        job_id="",
        budget=0.0,
        status=AdaptiveAccessRequestPreferenceStatus.REQUESTED,
    )


class AdaptiveAccessRequestPreferenceRule(Protocol):
    """A rule a adaptive access request preference must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveAccessRequestPreference) -> list[str]: ...


@dataclass
class AdaptiveAccessRequestPreferenceOwnerTeamLengthRule:
    max_length: int

    def check(self, item: AdaptiveAccessRequestPreference) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAccessRequestPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveAccessRequestPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAccessRequestPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveAccessRequestPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveAccessRequestPreferenceValidator:
    """Runs every rule of a adaptive access request preference."""

    rules: list[AdaptiveAccessRequestPreferenceRule]

    def validate(self, item: AdaptiveAccessRequestPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveAccessRequestPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveAccessRequestPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_access_request_preference_validator() -> AdaptiveAccessRequestPreferenceValidator:
    return AdaptiveAccessRequestPreferenceValidator(
        rules=[AdaptiveAccessRequestPreferenceOwnerTeamLengthRule(max_length=32), AdaptiveAccessRequestPreferenceCodeLengthRule(max_length=3600), AdaptiveAccessRequestPreferenceCodePrefixRule(prefix="Q")],
    )


class AdaptiveAccessRequestPreferenceStep(Protocol):
    """One step of the adaptive access request preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveAccessRequestPreference, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveAccessRequestPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveAccessRequestPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveAccessRequestPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveAccessRequestPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentAdaptiveAccessRequestPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: AdaptiveAccessRequestPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveAccessRequestPreferenceEngine:
    """Runs the adaptive access request preference steps in order and keeps a trace of each."""

    steps: list[AdaptiveAccessRequestPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveAccessRequestPreference) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[AdaptiveAccessRequestPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_access_request_preference_engine(flags: Registry) -> AdaptiveAccessRequestPreferenceEngine:
    return AdaptiveAccessRequestPreferenceEngine(
        steps=[FlaggedAdaptiveAccessRequestPreferenceAdjuster(flags=flags, flag="adaptive-access-request-preference-weighted", percent=-6.8), TieredAdaptiveAccessRequestPreferenceAdjuster(bounds=[1183.0, 6050.0, 7045.0], rates=[0.93, 1.09, 1.05]), SegmentAdaptiveAccessRequestPreferenceAdjuster(factors={"online": 1.0, "east": 0.96})],
        trace=[],
        floor=1.8,
        ceiling=68886.1,
    )


@dataclass
class AdaptiveAccessRequestPreferenceView:
    """How screens and exports show a adaptive access request preference."""

    code: str
    name: str
    segment: str
    owner_team: str
    job_id_text: str
    budget_text: str
    status_label: str


def to_adaptive_access_request_preference_view(
    item: AdaptiveAccessRequestPreference,
) -> AdaptiveAccessRequestPreferenceView:
    return AdaptiveAccessRequestPreferenceView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 80),
        segment=item.segment,
        owner_team=item.owner_team,
        job_id_text=truncate(item.job_id, 40),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_access_request_preference_views(
    items: list[AdaptiveAccessRequestPreference],
) -> list[AdaptiveAccessRequestPreferenceView]:
    views: list[AdaptiveAccessRequestPreferenceView] = []
    for item in items:
        views.append(to_adaptive_access_request_preference_view(item))
    return views


def sum_adaptive_access_request_preference_view(view: AdaptiveAccessRequestPreferenceView) -> float:
    parsed_budget = float(view.budget_text)
    return parsed_budget


@dataclass
class AdaptiveAccessRequestPreferenceReport:
    """Totals of adaptive access request preferences by segment."""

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


def build_adaptive_access_request_preference_report(
    title: str,
    items: list[AdaptiveAccessRequestPreference],
    clock: Clock,
) -> AdaptiveAccessRequestPreferenceReport:
    groups: dict[str, list[AdaptiveAccessRequestPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveAccessRequestPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AdaptiveAccessRequestPreferenceReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


def adaptive_access_request_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_adaptive_access_request_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_audit_plans_for_preference(items: list[PrimaryAuditPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_adaptive_access_request_preferences_from_plan(
    items: list[PrimaryAuditPlan],
) -> list[AdaptiveAccessRequestPreference]:
    out: list[AdaptiveAccessRequestPreference] = []
    for item in items:
        derived = new_adaptive_access_request_preference(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_adaptive_access_request_preference(item: AdaptiveAccessRequestPreference) -> str:
    return normalize_capped_audit_digest_code(item.code)
