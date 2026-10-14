"""Parameter quotas: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ParameterQuotaStatus(StrEnum):
    """Where a parameter quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ParameterQuota:
    """One parameter quota, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    updated_at: int
    external_ref: str
    pinned: bool
    approved: bool
    name: str
    archived: bool
    status: ParameterQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ParameterQuotaStatus) -> bool:
        match self.status:
            case ParameterQuotaStatus.DRAFT:
                return next_ == ParameterQuotaStatus.ACTIVE or next_ == ParameterQuotaStatus.CLOSED
            case ParameterQuotaStatus.PENDING:
                match next_:
                    case ParameterQuotaStatus.ACTIVE | ParameterQuotaStatus.SUSPENDED:
                        return True
                return False
            case ParameterQuotaStatus.ACTIVE:
                return next_ == ParameterQuotaStatus.SUSPENDED or next_ == ParameterQuotaStatus.CLOSED
            case ParameterQuotaStatus.SUSPENDED:
                return next_ == ParameterQuotaStatus.CLOSED
        return False

    def move_to(self, next_: ParameterQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'parameter quota'} {self.code}"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> ParameterQuota:
        return ParameterQuota(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            updated_at=self.updated_at,
            external_ref=self.external_ref,
            pinned=self.pinned,
            approved=self.approved,
            name=self.name,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_parameter_quota(code: str, label: str) -> ParameterQuota:
    """Starts a parameter quota in status draft."""
    return ParameterQuota(
        code=code,
        label=label,
        job_id="",
        updated_at=0,
        external_ref="",
        pinned=False,
        approved=False,
        name="",
        archived=False,
        status=ParameterQuotaStatus.DRAFT,
    )


class ParameterQuotaRule(Protocol):
    """A rule a parameter quota must pass. Check returns its problems, or none."""

    def check(self, item: ParameterQuota) -> list[str]: ...


@dataclass
class ParameterQuotaCodeLengthRule:
    max_length: int

    def check(self, item: ParameterQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterQuotaRequiredLabelRule:
    message: str

    def check(self, item: ParameterQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterQuotaCodePrefixRule:
    prefix: str

    def check(self, item: ParameterQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterQuotaAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: ParameterQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is too long"]
        return []


@dataclass
class ParameterQuotaValidator:
    """Runs every rule of a parameter quota."""

    rules: list[ParameterQuotaRule]

    def validate(self, item: ParameterQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_quota_validator() -> ParameterQuotaValidator:
    return ParameterQuotaValidator(
        rules=[ParameterQuotaCodeLengthRule(max_length=64), ParameterQuotaRequiredLabelRule(message="parameter quota needs this field"), ParameterQuotaCodePrefixRule(prefix="Q"), ParameterQuotaAllowedJobIdRule(allowed=["manual", "regional"])],
    )


@dataclass
class ParameterQuotaView:
    """How screens and exports show a parameter quota."""

    code: str
    label_text: str
    job_id: str
    updated_at: str
    external_ref_text: str
    pinned: str
    approved_text: str
    name: str
    archived: str
    status_label: str


def to_parameter_quota_view(item: ParameterQuota) -> ParameterQuotaView:
    return ParameterQuotaView(
        code=item.code,
        label_text=item.label,
        job_id=item.job_id,
        updated_at=str(item.updated_at),
        external_ref_text=item.external_ref,
        pinned=f"{item.pinned}",
        approved_text=f"{item.approved}",
        name=item.name,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_parameter_quota_views(items: list[ParameterQuota]) -> list[ParameterQuotaView]:
    views: list[ParameterQuotaView] = []
    for item in items:
        views.append(to_parameter_quota_view(item))
    return views


def sum_parameter_quota_view(view: ParameterQuotaView) -> float:
    parsed_updated_at = int(view.updated_at)
    return float(parsed_updated_at)


def normalize_parameter_quota_code(code: str) -> str:
    """Puts a parameter quota code in its canonical PQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PQ-"):
        return clean
    return f"PQ-{clean.replace(' ', '-')}"


def merge_parameter_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_parameter_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
