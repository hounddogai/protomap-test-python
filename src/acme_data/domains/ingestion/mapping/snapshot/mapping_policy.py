"""Mapping policies: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MappingPolicyStatus(StrEnum):
    """Where a mapping policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MappingPolicy:
    """A mapping policy. Its code is unique within a tenant."""

    code: str
    name: str
    ratio: float
    budget: float
    approved: bool
    owner_team: str
    status: MappingPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingPolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MappingPolicyStatus) -> bool:
        match self.status:
            case MappingPolicyStatus.CREATED:
                return next_ == MappingPolicyStatus.VALIDATED
            case MappingPolicyStatus.VALIDATED:
                match next_:
                    case MappingPolicyStatus.RETIRED:
                        return True
                return False
            case MappingPolicyStatus.PUBLISHED:
                return next_ == MappingPolicyStatus.RETIRED
        return False

    def move_to(self, next_: MappingPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_volume(self) -> float:
        return round(self.ratio * self.budget, 2)

    def copy(self) -> MappingPolicy:
        return MappingPolicy(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            budget=self.budget,
            approved=self.approved,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_mapping_policy(code: str, name: str) -> MappingPolicy:
    """Starts a mapping policy in status created."""
    return MappingPolicy(
        code=code,
        name=name,
        ratio=0.0,
        budget=0.0,
        approved=False,
        owner_team="",
        status=MappingPolicyStatus.CREATED,
    )


class MappingPolicyRule(Protocol):
    """A rule a mapping policy must pass. Check returns its problems, or none."""

    def check(self, item: MappingPolicy) -> list[str]: ...


@dataclass
class MappingPolicyRequiredOwnerTeamRule:
    message: str

    def check(self, item: MappingPolicy) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingPolicyApprovedGuardRule:
    limit: float

    def check(self, item: MappingPolicy) -> list[str]:
        if item.approved and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while approved"]
        return []


@dataclass
class MappingPolicyOwnerTeamLengthRule:
    max_length: int

    def check(self, item: MappingPolicy) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingPolicyRequiredNameRule:
    message: str

    def check(self, item: MappingPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingPolicyValidator:
    """Runs every rule of a mapping policy."""

    rules: list[MappingPolicyRule]

    def validate(self, item: MappingPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_policy_validator() -> MappingPolicyValidator:
    return MappingPolicyValidator(
        rules=[MappingPolicyRequiredOwnerTeamRule(message="mapping policy needs an entry"), MappingPolicyApprovedGuardRule(limit=4.5), MappingPolicyOwnerTeamLengthRule(max_length=80), MappingPolicyRequiredNameRule(message="mapping policy needs an entry")],
    )


@dataclass
class MappingPolicyReport:
    """Totals of mapping policies by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_mapping_policy_report(title: str, items: list[MappingPolicy], clock: Clock) -> MappingPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return MappingPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_mapping_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def mapping_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55844.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55844.0:
            break
        spent += amount
        accepted += 1
    return accepted
