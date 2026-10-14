"""Rolling query cost targets: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RollingQueryCostTargetStatus(StrEnum):
    """Where a rolling query cost target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingQueryCostTarget:
    """The record of a rolling query cost target and its current status."""

    code: str
    title: str
    ratio: float
    capacity: int
    summary: str
    contact_email: str
    segment: str
    status: RollingQueryCostTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingQueryCostTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingQueryCostTargetStatus) -> bool:
        match self.status:
            case RollingQueryCostTargetStatus.CREATED:
                match next_:
                    case RollingQueryCostTargetStatus.VALIDATED | RollingQueryCostTargetStatus.PUBLISHED:
                        return True
                return False
            case RollingQueryCostTargetStatus.VALIDATED:
                match next_:
                    case RollingQueryCostTargetStatus.PUBLISHED:
                        return True
                return False
            case RollingQueryCostTargetStatus.PUBLISHED:
                match next_:
                    case RollingQueryCostTargetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingQueryCostTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling query cost target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_value(self) -> float:
        return round(float(self.capacity) - self.ratio, 2)

    def copy(self) -> RollingQueryCostTarget:
        return RollingQueryCostTarget(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            capacity=self.capacity,
            summary=self.summary,
            contact_email=self.contact_email,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_query_cost_target(code: str, title: str) -> RollingQueryCostTarget:
    """Starts a rolling query cost target in status created."""
    return RollingQueryCostTarget(
        code=code,
        title=title,
        ratio=0.0,
        capacity=0,
        summary="",
        contact_email="",
        segment="",
        status=RollingQueryCostTargetStatus.CREATED,
    )


class RollingQueryCostTargetRule(Protocol):
    """A rule a rolling query cost target must pass. Check returns its problems, or none."""

    def check(self, item: RollingQueryCostTarget) -> list[str]: ...


@dataclass
class RollingQueryCostTargetRequiredTitleRule:
    message: str

    def check(self, item: RollingQueryCostTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingQueryCostTargetRequiredContactEmailRule:
    message: str

    def check(self, item: RollingQueryCostTarget) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingQueryCostTargetCodePrefixRule:
    prefix: str

    def check(self, item: RollingQueryCostTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingQueryCostTargetAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: RollingQueryCostTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is missing"]
        return []


@dataclass
class RollingQueryCostTargetContactEmailLengthRule:
    max_length: int

    def check(self, item: RollingQueryCostTarget) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingQueryCostTargetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RollingQueryCostTarget) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingQueryCostTargetValidator:
    """Runs every rule of a rolling query cost target."""

    rules: list[RollingQueryCostTargetRule]

    def validate(self, item: RollingQueryCostTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingQueryCostTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingQueryCostTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_query_cost_target_validator() -> RollingQueryCostTargetValidator:
    return RollingQueryCostTargetValidator(
        rules=[RollingQueryCostTargetRequiredTitleRule(message="rolling query cost target needs a value"), RollingQueryCostTargetRequiredContactEmailRule(message="rolling query cost target needs an entry"), RollingQueryCostTargetCodePrefixRule(prefix="ACM"), RollingQueryCostTargetAllowedSegmentRule(allowed=["legacy", "manual"]), RollingQueryCostTargetContactEmailLengthRule(max_length=80), RollingQueryCostTargetCapacityRangeRule(min=80, max=1000)],
    )


@dataclass
class RollingQueryCostTargetView:
    """How screens and exports show a rolling query cost target."""

    code_text: str
    title_text: str
    ratio_text: str
    capacity: str
    summary_text: str
    contact_email: str
    segment: str
    status_label: str


def to_rolling_query_cost_target_view(item: RollingQueryCostTarget) -> RollingQueryCostTargetView:
    return RollingQueryCostTargetView(
        code_text=truncate(item.code, 120),
        title_text=item.title,
        ratio_text=format(item.ratio, ".2f"),
        capacity=str(item.capacity),
        summary_text=truncate(item.summary, 120),
        contact_email=item.contact_email,
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_query_cost_target_views(items: list[RollingQueryCostTarget]) -> list[RollingQueryCostTargetView]:
    views: list[RollingQueryCostTargetView] = []
    for item in items:
        views.append(to_rolling_query_cost_target_view(item))
    return views


def sum_rolling_query_cost_target_view(view: RollingQueryCostTargetView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_capacity = int(view.capacity)
    return parsed_ratio + float(parsed_capacity)


def normalize_rolling_query_cost_target_code(code: str) -> str:
    """Puts a rolling query cost target code in its canonical RQCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RQCT-"):
        return clean
    return f"RQCT-{clean.replace(' ', '-')}"


def rolling_query_cost_target_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def rolling_query_cost_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def rolling_query_cost_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
