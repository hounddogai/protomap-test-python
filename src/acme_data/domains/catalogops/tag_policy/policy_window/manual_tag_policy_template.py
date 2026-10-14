"""Manual tag policy templates: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualTagPolicyTemplateStatus(StrEnum):
    """Where a manual tag policy template is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualTagPolicyTemplate:
    """A manual tag policy template. Its code is unique within a tenant."""

    code: str
    name: str
    drift: float
    schema_version: int
    label: str
    created_at: int
    budget: float
    grace_days: int
    timezone: str
    status: ManualTagPolicyTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTagPolicyTemplateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualTagPolicyTemplateStatus) -> bool:
        match self.status:
            case ManualTagPolicyTemplateStatus.IDLE:
                match next_:
                    case ManualTagPolicyTemplateStatus.STOPPED:
                        return True
                return False
            case ManualTagPolicyTemplateStatus.WARMING:
                match next_:
                    case ManualTagPolicyTemplateStatus.DRAINING:
                        return True
                return False
            case ManualTagPolicyTemplateStatus.READY:
                return next_ == ManualTagPolicyTemplateStatus.STOPPED
            case ManualTagPolicyTemplateStatus.DRAINING:
                return next_ == ManualTagPolicyTemplateStatus.STOPPED
        return False

    def move_to(self, next_: ManualTagPolicyTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual tag policy template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'manual tag policy template'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.grace_days) * self.drift, 2)

    def copy(self) -> ManualTagPolicyTemplate:
        return ManualTagPolicyTemplate(
            code=self.code,
            name=self.name,
            drift=self.drift,
            schema_version=self.schema_version,
            label=self.label,
            created_at=self.created_at,
            budget=self.budget,
            grace_days=self.grace_days,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_tag_policy_template(code: str, name: str) -> ManualTagPolicyTemplate:
    """Starts a manual tag policy template in status idle."""
    return ManualTagPolicyTemplate(
        code=code,
        name=name,
        drift=0.0,
        schema_version=0,
        label="",
        created_at=0,
        budget=0.0,
        grace_days=0,
        timezone="",
        status=ManualTagPolicyTemplateStatus.IDLE,
    )


class ManualTagPolicyTemplateRule(Protocol):
    """A rule a manual tag policy template must pass. Check returns its problems, or none."""

    def check(self, item: ManualTagPolicyTemplate) -> list[str]: ...


@dataclass
class ManualTagPolicyTemplateCodeLengthRule:
    max_length: int

    def check(self, item: ManualTagPolicyTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualTagPolicyTemplateLabelLengthRule:
    max_length: int

    def check(self, item: ManualTagPolicyTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualTagPolicyTemplateCodePrefixRule:
    prefix: str

    def check(self, item: ManualTagPolicyTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualTagPolicyTemplateRequiredTimezoneRule:
    message: str

    def check(self, item: ManualTagPolicyTemplate) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTagPolicyTemplateValidator:
    """Runs every rule of a manual tag policy template."""

    rules: list[ManualTagPolicyTemplateRule]

    def validate(self, item: ManualTagPolicyTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualTagPolicyTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTagPolicyTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_tag_policy_template_validator() -> ManualTagPolicyTemplateValidator:
    return ManualTagPolicyTemplateValidator(
        rules=[ManualTagPolicyTemplateCodeLengthRule(max_length=16), ManualTagPolicyTemplateLabelLengthRule(max_length=16), ManualTagPolicyTemplateCodePrefixRule(prefix="ACM"), ManualTagPolicyTemplateRequiredTimezoneRule(message="manual tag policy template needs an entry")],
    )


@dataclass
class ManualTagPolicyTemplateView:
    """How screens and exports show a manual tag policy template."""

    code: str
    name: str
    drift: str
    schema_version: str
    label_text: str
    created_at_text: str
    budget: str
    grace_days: str
    timezone: str
    status_label: str


def to_manual_tag_policy_template_view(item: ManualTagPolicyTemplate) -> ManualTagPolicyTemplateView:
    return ManualTagPolicyTemplateView(
        code=item.code,
        name=truncate(item.name, 120),
        drift=format(item.drift, ".2f"),
        schema_version=str(item.schema_version),
        label_text=item.label,
        created_at_text=str(item.created_at),
        budget=format(item.budget, ".2f"),
        grace_days=str(item.grace_days),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_manual_tag_policy_template_views(items: list[ManualTagPolicyTemplate]) -> list[ManualTagPolicyTemplateView]:
    views: list[ManualTagPolicyTemplateView] = []
    for item in items:
        views.append(to_manual_tag_policy_template_view(item))
    return views


def sum_manual_tag_policy_template_view(view: ManualTagPolicyTemplateView) -> float:
    parsed_drift = float(view.drift)
    parsed_schema_version = int(view.schema_version)
    parsed_created_at = int(view.created_at_text)
    return parsed_drift + float(parsed_schema_version) + float(parsed_created_at)


@dataclass
class ManualTagPolicyTemplateReport:
    """Totals of manual tag policy templates by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_manual_tag_policy_template_report(
    title: str,
    items: list[ManualTagPolicyTemplate],
    clock: Clock,
) -> ManualTagPolicyTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualTagPolicyTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_tag_policy_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_manual_tag_policy_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-tag-policy-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_manual_tag_policy_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
