"""Global deployment budgets: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalDeploymentBudgetStatus(StrEnum):
    """Where a global deployment budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalDeploymentBudget:
    """A global deployment budget. Its code is unique within a tenant."""

    code: str
    label: str
    name: str
    job_id: str
    approved: bool
    updated_at: int
    checksum: str
    segment: str
    margin: float
    owner_team: str
    status: GlobalDeploymentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeploymentBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeploymentBudgetStatus) -> bool:
        match self.status:
            case GlobalDeploymentBudgetStatus.NEW:
                match next_:
                    case GlobalDeploymentBudgetStatus.RUNNING | GlobalDeploymentBudgetStatus.FAILED:
                        return True
                return False
            case GlobalDeploymentBudgetStatus.QUEUED:
                return next_ == GlobalDeploymentBudgetStatus.RUNNING or next_ == GlobalDeploymentBudgetStatus.DONE
            case GlobalDeploymentBudgetStatus.RUNNING:
                return next_ == GlobalDeploymentBudgetStatus.DONE or next_ == GlobalDeploymentBudgetStatus.FAILED
            case GlobalDeploymentBudgetStatus.DONE:
                return next_ == GlobalDeploymentBudgetStatus.FAILED
        return False

    def move_to(self, next_: GlobalDeploymentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global deployment budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(self.margin * float(self.updated_at), 2)

    def copy(self) -> GlobalDeploymentBudget:
        return GlobalDeploymentBudget(
            code=self.code,
            label=self.label,
            name=self.name,
            job_id=self.job_id,
            approved=self.approved,
            updated_at=self.updated_at,
            checksum=self.checksum,
            segment=self.segment,
            margin=self.margin,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_global_deployment_budget(code: str, label: str) -> GlobalDeploymentBudget:
    """Starts a global deployment budget in status new."""
    return GlobalDeploymentBudget(
        code=code,
        label=label,
        name="",
        job_id="",
        approved=False,
        updated_at=0,
        checksum="",
        segment="",
        margin=0.0,
        owner_team="",
        status=GlobalDeploymentBudgetStatus.NEW,
    )


class GlobalDeploymentBudgetRule(Protocol):
    """A rule a global deployment budget must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeploymentBudget) -> list[str]: ...


@dataclass
class GlobalDeploymentBudgetNameLengthRule:
    max_length: int

    def check(self, item: GlobalDeploymentBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeploymentBudgetRequiredLabelRule:
    message: str

    def check(self, item: GlobalDeploymentBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeploymentBudgetLabelLengthRule:
    max_length: int

    def check(self, item: GlobalDeploymentBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeploymentBudgetJobIdLengthRule:
    max_length: int

    def check(self, item: GlobalDeploymentBudget) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeploymentBudgetRequiredJobIdRule:
    message: str

    def check(self, item: GlobalDeploymentBudget) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeploymentBudgetCodeLengthRule:
    max_length: int

    def check(self, item: GlobalDeploymentBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeploymentBudgetValidator:
    """Runs every rule of a global deployment budget."""

    rules: list[GlobalDeploymentBudgetRule]

    def validate(self, item: GlobalDeploymentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalDeploymentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeploymentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_deployment_budget_validator() -> GlobalDeploymentBudgetValidator:
    return GlobalDeploymentBudgetValidator(
        rules=[GlobalDeploymentBudgetNameLengthRule(max_length=64), GlobalDeploymentBudgetRequiredLabelRule(message="global deployment budget needs this field"), GlobalDeploymentBudgetLabelLengthRule(max_length=1000), GlobalDeploymentBudgetJobIdLengthRule(max_length=80), GlobalDeploymentBudgetRequiredJobIdRule(message="global deployment budget needs a value"), GlobalDeploymentBudgetCodeLengthRule(max_length=16)],
    )


@dataclass
class GlobalDeploymentBudgetView:
    """How screens and exports show a global deployment budget."""

    code: str
    label: str
    name_text: str
    job_id_text: str
    approved: str
    updated_at: str
    checksum: str
    segment: str
    margin: str
    owner_team: str
    status_label: str


def to_global_deployment_budget_view(item: GlobalDeploymentBudget) -> GlobalDeploymentBudgetView:
    return GlobalDeploymentBudgetView(
        code=item.code,
        label=item.label,
        name_text=item.name,
        job_id_text=item.job_id,
        approved=f"{item.approved}",
        updated_at=str(item.updated_at),
        checksum=item.checksum,
        segment=item.segment,
        margin=format(item.margin, ".2f"),
        owner_team=truncate(item.owner_team, 64),
        status_label=f"{item.status}".upper(),
    )


def to_global_deployment_budget_views(items: list[GlobalDeploymentBudget]) -> list[GlobalDeploymentBudgetView]:
    views: list[GlobalDeploymentBudgetView] = []
    for item in items:
        views.append(to_global_deployment_budget_view(item))
    return views


def sum_global_deployment_budget_view(view: GlobalDeploymentBudgetView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_margin = float(view.margin)
    return float(parsed_updated_at) + parsed_margin


def probe_global_deployment_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-deployment-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_global_deployment_budget(score: float) -> str:
    """Names the band a global deployment budget score falls in."""
    if score < 2.2:
        return "critical"
    if score < 33.9:
        return "ok"
    if score < 87.0:
        return "minimal"
    if score < 88.7:
        return "elevated"
    return "medium"
