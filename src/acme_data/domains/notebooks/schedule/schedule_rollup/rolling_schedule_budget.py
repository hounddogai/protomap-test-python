"""Rolling schedule budgets: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.segment.adaptive_snapshot_tier import adaptive_snapshot_tier_weight
from acme_data.domains.notebooks.snapshot.segment.default_snapshot_assignment import DefaultSnapshotAssignment
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingScheduleBudgetStatus(StrEnum):
    """Where a rolling schedule budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingScheduleBudget:
    """One rolling schedule budget, with what the planners need to act on it."""

    code: str
    name: str
    contact_email: str
    grace_days: int
    channel: str
    bytes_scanned: int
    description: str
    sample_rate: float
    rate: float
    unit: str
    status: RollingScheduleBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingScheduleBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingScheduleBudgetStatus) -> bool:
        match self.status:
            case RollingScheduleBudgetStatus.CREATED:
                match next_:
                    case RollingScheduleBudgetStatus.VALIDATED | RollingScheduleBudgetStatus.PUBLISHED:
                        return True
                return False
            case RollingScheduleBudgetStatus.VALIDATED:
                return next_ == RollingScheduleBudgetStatus.PUBLISHED
            case RollingScheduleBudgetStatus.PUBLISHED:
                match next_:
                    case RollingScheduleBudgetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingScheduleBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling schedule budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_total(self) -> float:
        return round(float(self.bytes_scanned) + self.sample_rate, 2)

    def copy(self) -> RollingScheduleBudget:
        return RollingScheduleBudget(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            grace_days=self.grace_days,
            channel=self.channel,
            bytes_scanned=self.bytes_scanned,
            description=self.description,
            sample_rate=self.sample_rate,
            rate=self.rate,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_schedule_budget(code: str, name: str) -> RollingScheduleBudget:
    """Starts a rolling schedule budget in status created."""
    return RollingScheduleBudget(
        code=code,
        name=name,
        contact_email="",
        grace_days=0,
        channel="",
        bytes_scanned=0,
        description="",
        sample_rate=0.0,
        rate=0.0,
        unit="",
        status=RollingScheduleBudgetStatus.CREATED,
    )


class RollingScheduleBudgetRule(Protocol):
    """A rule a rolling schedule budget must pass. Check returns its problems, or none."""

    def check(self, item: RollingScheduleBudget) -> list[str]: ...


@dataclass
class RollingScheduleBudgetRequiredChannelRule:
    message: str

    def check(self, item: RollingScheduleBudget) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingScheduleBudgetRateRangeRule:
    min: float
    max: float

    def check(self, item: RollingScheduleBudget) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingScheduleBudgetChannelLengthRule:
    max_length: int

    def check(self, item: RollingScheduleBudget) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingScheduleBudgetValidator:
    """Runs every rule of a rolling schedule budget."""

    rules: list[RollingScheduleBudgetRule]

    def validate(self, item: RollingScheduleBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingScheduleBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingScheduleBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_schedule_budget_validator() -> RollingScheduleBudgetValidator:
    return RollingScheduleBudgetValidator(
        rules=[RollingScheduleBudgetRequiredChannelRule(message="rolling schedule budget needs a value"), RollingScheduleBudgetRateRangeRule(min=7.1, max=388.8), RollingScheduleBudgetChannelLengthRule(max_length=80)],
    )


@dataclass
class RollingScheduleBudgetView:
    """How screens and exports show a rolling schedule budget."""

    code: str
    name_text: str
    contact_email: str
    grace_days_text: str
    channel_text: str
    bytes_scanned: str
    description: str
    sample_rate: str
    rate_text: str
    unit: str
    status_label: str


def to_rolling_schedule_budget_view(item: RollingScheduleBudget) -> RollingScheduleBudgetView:
    return RollingScheduleBudgetView(
        code=item.code,
        name_text=item.name,
        contact_email=item.contact_email,
        grace_days_text=str(item.grace_days),
        channel_text=item.channel,
        bytes_scanned=str(item.bytes_scanned),
        description=item.description,
        sample_rate=format(item.sample_rate, ".2f"),
        rate_text=format(item.rate, ".2f"),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_schedule_budget_views(items: list[RollingScheduleBudget]) -> list[RollingScheduleBudgetView]:
    views: list[RollingScheduleBudgetView] = []
    for item in items:
        views.append(to_rolling_schedule_budget_view(item))
    return views


def sum_rolling_schedule_budget_view(view: RollingScheduleBudgetView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_grace_days) + float(parsed_bytes_scanned) + parsed_sample_rate


def probe_rolling_schedule_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-schedule-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_rolling_schedule_budget_code(code: str) -> str:
    """Puts a rolling schedule budget code in its canonical RSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSB-"):
        return clean
    return f"RSB-{clean.replace(' ', '-')}"


def rolling_schedule_budget_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_default_snapshot_assignments_for_budget(items: list[DefaultSnapshotAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_rolling_schedule_budgets_from_assignment(
    items: list[DefaultSnapshotAssignment],
) -> list[RollingScheduleBudget]:
    out: list[RollingScheduleBudget] = []
    for item in items:
        derived = new_rolling_schedule_budget(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def split_rolling_schedule_budget(item: RollingScheduleBudget) -> float:
    return adaptive_snapshot_tier_weight(1, True)
