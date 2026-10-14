"""Scheduled quarantine templates: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledQuarantineTemplateStatus(StrEnum):
    """Where a scheduled quarantine template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledQuarantineTemplate:
    """The record of a scheduled quarantine template and its current status."""

    code: str
    label: str
    summary: str
    updated_at: int
    weight: float
    notes: str
    starts_at: int
    drift: float
    margin: float
    contact_email: str
    status: ScheduledQuarantineTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQuarantineTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQuarantineTemplateStatus) -> bool:
        match self.status:
            case ScheduledQuarantineTemplateStatus.DRAFT:
                return next_ == ScheduledQuarantineTemplateStatus.ACTIVE or next_ == ScheduledQuarantineTemplateStatus.SUSPENDED
            case ScheduledQuarantineTemplateStatus.PENDING:
                return next_ == ScheduledQuarantineTemplateStatus.SUSPENDED or next_ == ScheduledQuarantineTemplateStatus.CLOSED
            case ScheduledQuarantineTemplateStatus.ACTIVE:
                match next_:
                    case ScheduledQuarantineTemplateStatus.CLOSED:
                        return True
                return False
            case ScheduledQuarantineTemplateStatus.SUSPENDED:
                match next_:
                    case ScheduledQuarantineTemplateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledQuarantineTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled quarantine template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'scheduled quarantine template'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.updated_at) * float(self.starts_at), 2)

    def copy(self) -> ScheduledQuarantineTemplate:
        return ScheduledQuarantineTemplate(
            code=self.code,
            label=self.label,
            summary=self.summary,
            updated_at=self.updated_at,
            weight=self.weight,
            notes=self.notes,
            starts_at=self.starts_at,
            drift=self.drift,
            margin=self.margin,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_quarantine_template(code: str, label: str) -> ScheduledQuarantineTemplate:
    """Starts a scheduled quarantine template in status draft."""
    return ScheduledQuarantineTemplate(
        code=code,
        label=label,
        summary="",
        updated_at=0,
        weight=0.0,
        notes="",
        starts_at=0,
        drift=0.0,
        margin=0.0,
        contact_email="",
        status=ScheduledQuarantineTemplateStatus.DRAFT,
    )


class ScheduledQuarantineTemplateRule(Protocol):
    """A rule a scheduled quarantine template must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQuarantineTemplate) -> list[str]: ...


@dataclass
class ScheduledQuarantineTemplateCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledQuarantineTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledQuarantineTemplateAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: ScheduledQuarantineTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is missing"]
        return []


@dataclass
class ScheduledQuarantineTemplateWeightRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledQuarantineTemplate) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ScheduledQuarantineTemplateRequiredSummaryRule:
    message: str

    def check(self, item: ScheduledQuarantineTemplate) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQuarantineTemplateValidator:
    """Runs every rule of a scheduled quarantine template."""

    rules: list[ScheduledQuarantineTemplateRule]

    def validate(self, item: ScheduledQuarantineTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledQuarantineTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQuarantineTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_quarantine_template_validator() -> ScheduledQuarantineTemplateValidator:
    return ScheduledQuarantineTemplateValidator(
        rules=[ScheduledQuarantineTemplateCodePrefixRule(prefix="OPS"), ScheduledQuarantineTemplateAllowedContactEmailRule(allowed=[]), ScheduledQuarantineTemplateWeightRangeRule(min=7.2, max=2529.2), ScheduledQuarantineTemplateRequiredSummaryRule(message="scheduled quarantine template needs this field")],
    )


class ScheduledQuarantineTemplateModifier(Protocol):
    """One step of the scheduled quarantine template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledQuarantineTemplate, value: float) -> float: ...


@dataclass
class PercentScheduledQuarantineTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledQuarantineTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedScheduledQuarantineTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledQuarantineTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelScheduledQuarantineTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledQuarantineTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledQuarantineTemplateEngine:
    """Runs the scheduled quarantine template steps in order and keeps a trace of each."""

    steps: list[ScheduledQuarantineTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledQuarantineTemplate) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledQuarantineTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_quarantine_template_engine(flags: Registry) -> ScheduledQuarantineTemplateEngine:
    return ScheduledQuarantineTemplateEngine(
        steps=[PercentScheduledQuarantineTemplateAdjuster(percent=2.4), FlaggedScheduledQuarantineTemplateAdjuster(flags=flags, flag="scheduled-quarantine-template-manual", percent=3.5), LabelScheduledQuarantineTemplateAdjuster(factors={"online": 1.23, "central": 1.08, "east": 1.34})],
        trace=[],
        floor=3.3,
        ceiling=51023.9,
    )


@dataclass
class ScheduledQuarantineTemplateView:
    """How screens and exports show a scheduled quarantine template."""

    code: str
    label: str
    summary_text: str
    updated_at: str
    weight: str
    notes: str
    starts_at: str
    drift_text: str
    margin: str
    contact_email: str
    status_label: str


def to_scheduled_quarantine_template_view(item: ScheduledQuarantineTemplate) -> ScheduledQuarantineTemplateView:
    return ScheduledQuarantineTemplateView(
        code=item.code,
        label=item.label,
        summary_text=item.summary,
        updated_at=str(item.updated_at),
        weight=format(item.weight, ".2f"),
        notes=item.notes,
        starts_at=str(item.starts_at),
        drift_text=format(item.drift, ".2f"),
        margin=format(item.margin, ".2f"),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_quarantine_template_views(
    items: list[ScheduledQuarantineTemplate],
) -> list[ScheduledQuarantineTemplateView]:
    views: list[ScheduledQuarantineTemplateView] = []
    for item in items:
        views.append(to_scheduled_quarantine_template_view(item))
    return views


def sum_scheduled_quarantine_template_view(view: ScheduledQuarantineTemplateView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_weight = float(view.weight)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_updated_at) + parsed_weight + float(parsed_starts_at)


def normalize_scheduled_quarantine_template_code(code: str) -> str:
    """Puts a scheduled quarantine template code in its canonical SQT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQT-"):
        return clean
    return f"SQT-{clean.replace(' ', '-')}"


def probe_scheduled_quarantine_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-quarantine-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_quarantine_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3816.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3816.0:
            break
        spent += amount
        accepted += 1
    return accepted
