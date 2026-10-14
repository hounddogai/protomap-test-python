"""Schedule policies: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.draft.parameter_draft import parameter_draft_bucket
from acme_data.domains.notebooks.parameter.draft.parameter_quota import ParameterQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SchedulePolicyStatus(StrEnum):
    """Where a schedule policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SchedulePolicy:
    """A schedule policy as the schedule team keeps it."""

    code: str
    name: str
    channel: str
    external_ref: str
    checksum: str
    currency: str
    model_id: str
    job_id: str
    maximum: float
    notes: str
    status: SchedulePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchedulePolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SchedulePolicyStatus) -> bool:
        match self.status:
            case SchedulePolicyStatus.OPEN:
                match next_:
                    case SchedulePolicyStatus.RESOLVED | SchedulePolicyStatus.ARCHIVED:
                        return True
                return False
            case SchedulePolicyStatus.IN_REVIEW:
                return next_ == SchedulePolicyStatus.REOPENED or next_ == SchedulePolicyStatus.ARCHIVED
            case SchedulePolicyStatus.RESOLVED:
                return next_ == SchedulePolicyStatus.REOPENED
            case SchedulePolicyStatus.REOPENED:
                match next_:
                    case SchedulePolicyStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SchedulePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schedule policy'} {self.code}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> SchedulePolicy:
        return SchedulePolicy(
            code=self.code,
            name=self.name,
            channel=self.channel,
            external_ref=self.external_ref,
            checksum=self.checksum,
            currency=self.currency,
            model_id=self.model_id,
            job_id=self.job_id,
            maximum=self.maximum,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_schedule_policy(code: str, name: str) -> SchedulePolicy:
    """Starts a schedule policy in status open."""
    return SchedulePolicy(
        code=code,
        name=name,
        channel="",
        external_ref="",
        checksum="",
        currency="",
        model_id="",
        job_id="",
        maximum=0.0,
        notes="",
        status=SchedulePolicyStatus.OPEN,
    )


class SchedulePolicyRule(Protocol):
    """A rule a schedule policy must pass. Check returns its problems, or none."""

    def check(self, item: SchedulePolicy) -> list[str]: ...


@dataclass
class SchedulePolicyCodeLengthRule:
    max_length: int

    def check(self, item: SchedulePolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchedulePolicyNameLengthRule:
    max_length: int

    def check(self, item: SchedulePolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchedulePolicyRequiredNameRule:
    message: str

    def check(self, item: SchedulePolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SchedulePolicyRequiredCodeRule:
    message: str

    def check(self, item: SchedulePolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchedulePolicyValidator:
    """Runs every rule of a schedule policy."""

    rules: list[SchedulePolicyRule]

    def validate(self, item: SchedulePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchedulePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchedulePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_policy_validator() -> SchedulePolicyValidator:
    return SchedulePolicyValidator(
        rules=[SchedulePolicyCodeLengthRule(max_length=16), SchedulePolicyNameLengthRule(max_length=32), SchedulePolicyRequiredNameRule(message="schedule policy needs this field"), SchedulePolicyRequiredCodeRule(message="schedule policy needs an entry")],
    )


@dataclass
class SchedulePolicyView:
    """How screens and exports show a schedule policy."""

    code_text: str
    name: str
    channel_text: str
    external_ref_text: str
    checksum: str
    currency: str
    model_id_text: str
    job_id: str
    maximum: str
    notes: str
    status_label: str


def to_schedule_policy_view(item: SchedulePolicy) -> SchedulePolicyView:
    return SchedulePolicyView(
        code_text=truncate(item.code, 80),
        name=truncate(item.name, 40),
        channel_text=truncate(item.channel, 64),
        external_ref_text=truncate(item.external_ref, 40),
        checksum=item.checksum,
        currency=item.currency,
        model_id_text=item.model_id,
        job_id=item.job_id,
        maximum=format(item.maximum, ".2f"),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_schedule_policy_views(items: list[SchedulePolicy]) -> list[SchedulePolicyView]:
    views: list[SchedulePolicyView] = []
    for item in items:
        views.append(to_schedule_policy_view(item))
    return views


def sum_schedule_policy_view(view: SchedulePolicyView) -> float:
    parsed_maximum = float(view.maximum)
    return parsed_maximum


@dataclass
class SchedulePolicyReport:
    """Totals of schedule policies by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_schedule_policy_report(title: str, items: list[SchedulePolicy], clock: Clock) -> SchedulePolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SchedulePolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_schedule_policy(score: float) -> str:
    """Names the band a schedule policy score falls in."""
    if score < 1.9:
        return "ok"
    if score < 25.4:
        return "elevated"
    if score < 68.2:
        return "minimal"
    if score < 70.9:
        return "medium"
    return "watch"


def merge_schedule_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def schedule_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_parameter_quotas_for_policy(items: list[ParameterQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_schedule_policies_from_quota(items: list[ParameterQuota]) -> list[SchedulePolicy]:
    out: list[SchedulePolicy] = []
    for item in items:
        derived = new_schedule_policy(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_schedule_policy(item: SchedulePolicy) -> str:
    return parameter_draft_bucket(item.measured_value())
