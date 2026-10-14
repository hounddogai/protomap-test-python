"""Global access request quotas: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalAccessRequestQuotaStatus(StrEnum):
    """Where a global access request quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalAccessRequestQuota:
    """A global access request quota. Its code is unique within a tenant."""

    code: str
    name: str
    segment: str
    ceiling: float
    column: str
    archived: bool
    revision: int
    starts_at: int
    status: GlobalAccessRequestQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalAccessRequestQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalAccessRequestQuotaStatus) -> bool:
        match self.status:
            case GlobalAccessRequestQuotaStatus.CREATED:
                match next_:
                    case GlobalAccessRequestQuotaStatus.RETIRED:
                        return True
                return False
            case GlobalAccessRequestQuotaStatus.VALIDATED:
                return next_ == GlobalAccessRequestQuotaStatus.RETIRED
            case GlobalAccessRequestQuotaStatus.PUBLISHED:
                match next_:
                    case GlobalAccessRequestQuotaStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalAccessRequestQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global access request quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'global access request quota'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.starts_at) - self.ceiling, 2)

    def copy(self) -> GlobalAccessRequestQuota:
        return GlobalAccessRequestQuota(
            code=self.code,
            name=self.name,
            segment=self.segment,
            ceiling=self.ceiling,
            column=self.column,
            archived=self.archived,
            revision=self.revision,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_global_access_request_quota(code: str, name: str) -> GlobalAccessRequestQuota:
    """Starts a global access request quota in status created."""
    return GlobalAccessRequestQuota(
        code=code,
        name=name,
        segment="",
        ceiling=0.0,
        column="",
        archived=False,
        revision=0,
        starts_at=0,
        status=GlobalAccessRequestQuotaStatus.CREATED,
    )


class GlobalAccessRequestQuotaRule(Protocol):
    """A rule a global access request quota must pass. Check returns its problems, or none."""

    def check(self, item: GlobalAccessRequestQuota) -> list[str]: ...


@dataclass
class GlobalAccessRequestQuotaRequiredCodeRule:
    message: str

    def check(self, item: GlobalAccessRequestQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAccessRequestQuotaCodeLengthRule:
    max_length: int

    def check(self, item: GlobalAccessRequestQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAccessRequestQuotaCeilingRangeRule:
    min: float
    max: float

    def check(self, item: GlobalAccessRequestQuota) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalAccessRequestQuotaArchivedGuardRule:
    limit: float

    def check(self, item: GlobalAccessRequestQuota) -> list[str]:
        if item.archived and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while archived"]
        return []


@dataclass
class GlobalAccessRequestQuotaRequiredNameRule:
    message: str

    def check(self, item: GlobalAccessRequestQuota) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAccessRequestQuotaColumnLengthRule:
    max_length: int

    def check(self, item: GlobalAccessRequestQuota) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAccessRequestQuotaValidator:
    """Runs every rule of a global access request quota."""

    rules: list[GlobalAccessRequestQuotaRule]

    def validate(self, item: GlobalAccessRequestQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalAccessRequestQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalAccessRequestQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_access_request_quota_validator() -> GlobalAccessRequestQuotaValidator:
    return GlobalAccessRequestQuotaValidator(
        rules=[GlobalAccessRequestQuotaRequiredCodeRule(message="global access request quota needs a value"), GlobalAccessRequestQuotaCodeLengthRule(max_length=120), GlobalAccessRequestQuotaCeilingRangeRule(min=1.4, max=3135.3), GlobalAccessRequestQuotaArchivedGuardRule(limit=7.8), GlobalAccessRequestQuotaRequiredNameRule(message="global access request quota needs this field"), GlobalAccessRequestQuotaColumnLengthRule(max_length=86400)],
    )


def global_access_request_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69744.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69744.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_access_request_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-access-request-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_access_request_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
