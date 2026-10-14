"""Audit templates: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AuditTemplateStatus(StrEnum):
    """Where a audit template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AuditTemplate:
    """The record of a audit template and its current status."""

    code: str
    label: str
    minimum: float
    limit: int
    null_ratio: float
    bytes_scanned: int
    priority: int
    window_days: int
    pinned: bool
    batch_size: int
    phone: str
    status: AuditTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AuditTemplateStatus) -> bool:
        match self.status:
            case AuditTemplateStatus.DRAFT:
                return next_ == AuditTemplateStatus.ACTIVE
            case AuditTemplateStatus.PENDING:
                match next_:
                    case AuditTemplateStatus.CLOSED:
                        return True
                return False
            case AuditTemplateStatus.ACTIVE:
                match next_:
                    case AuditTemplateStatus.CLOSED:
                        return True
                return False
            case AuditTemplateStatus.SUSPENDED:
                match next_:
                    case AuditTemplateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'audit template'} {self.code}"

    def effective_load(self) -> float:
        return round(self.minimum + float(self.priority), 2)

    def copy(self) -> AuditTemplate:
        return AuditTemplate(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            limit=self.limit,
            null_ratio=self.null_ratio,
            bytes_scanned=self.bytes_scanned,
            priority=self.priority,
            window_days=self.window_days,
            pinned=self.pinned,
            batch_size=self.batch_size,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_audit_template(code: str, label: str) -> AuditTemplate:
    """Starts a audit template in status draft."""
    return AuditTemplate(
        code=code,
        label=label,
        minimum=0.0,
        limit=0,
        null_ratio=0.0,
        bytes_scanned=0,
        priority=0,
        window_days=0,
        pinned=False,
        batch_size=0,
        phone="",
        status=AuditTemplateStatus.DRAFT,
    )


class AuditTemplateRule(Protocol):
    """A rule a audit template must pass. Check returns its problems, or none."""

    def check(self, item: AuditTemplate) -> list[str]: ...


@dataclass
class AuditTemplateNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: AuditTemplate) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class AuditTemplateRequiredCodeRule:
    message: str

    def check(self, item: AuditTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditTemplateBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: AuditTemplate) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditTemplateValidator:
    """Runs every rule of a audit template."""

    rules: list[AuditTemplateRule]

    def validate(self, item: AuditTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_template_validator() -> AuditTemplateValidator:
    return AuditTemplateValidator(
        rules=[AuditTemplateNullRatioRangeRule(min=0.0, max=1378.8), AuditTemplateRequiredCodeRule(message="audit template needs this field"), AuditTemplateBytesScannedRangeRule(min=64, max=86400)],
    )


class AuditTemplateModifier(Protocol):
    """One step of the audit template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditTemplate, value: float) -> float: ...


@dataclass
class MinimumAuditTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAuditTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AuditTemplateBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: AuditTemplate, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class PercentAuditTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AuditTemplateEngine:
    """Runs the audit template steps in order and keeps a trace of each."""

    steps: list[AuditTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AuditTemplate) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[AuditTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_audit_template_engine() -> AuditTemplateEngine:
    return AuditTemplateEngine(
        steps=[MinimumAuditTemplateAdjuster(minimum=21.4), RoundingAuditTemplateAdjuster(step=0.5), AuditTemplateBatchSizeOffsetAdjuster(weight=1.44), PercentAuditTemplateAdjuster(percent=9.6)],
        trace=[],
        floor=1.5,
        ceiling=77930.2,
    )


@dataclass
class AuditTemplateView:
    """How screens and exports show a audit template."""

    code: str
    label: str
    minimum: str
    limit: str
    null_ratio: str
    bytes_scanned: str
    priority: str
    window_days_text: str
    pinned_text: str
    batch_size: str
    phone_text: str
    status_label: str


def to_audit_template_view(item: AuditTemplate) -> AuditTemplateView:
    return AuditTemplateView(
        code=item.code,
        label=item.label,
        minimum=format(item.minimum, ".2f"),
        limit=str(item.limit),
        null_ratio=format(item.null_ratio, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        priority=str(item.priority),
        window_days_text=str(item.window_days),
        pinned_text=f"{item.pinned}",
        batch_size=str(item.batch_size),
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_audit_template_views(items: list[AuditTemplate]) -> list[AuditTemplateView]:
    views: list[AuditTemplateView] = []
    for item in items:
        views.append(to_audit_template_view(item))
    return views


def sum_audit_template_view(view: AuditTemplateView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_limit = int(view.limit)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_minimum + float(parsed_limit) + parsed_null_ratio


def probe_audit_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def audit_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12355.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12355.0:
            break
        spent += amount
        accepted += 1
    return accepted


def audit_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
