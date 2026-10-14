"""Scheduled sync run quotas: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledSyncRunQuotaStatus(StrEnum):
    """Where a scheduled sync run quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledSyncRunQuota:
    """One scheduled sync run quota, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    window_days: int
    description: str
    status: ScheduledSyncRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSyncRunQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSyncRunQuotaStatus) -> bool:
        match self.status:
            case ScheduledSyncRunQuotaStatus.NEW:
                match next_:
                    case ScheduledSyncRunQuotaStatus.DONE | ScheduledSyncRunQuotaStatus.FAILED:
                        return True
                return False
            case ScheduledSyncRunQuotaStatus.QUEUED:
                return next_ == ScheduledSyncRunQuotaStatus.FAILED
            case ScheduledSyncRunQuotaStatus.RUNNING:
                match next_:
                    case ScheduledSyncRunQuotaStatus.DONE | ScheduledSyncRunQuotaStatus.FAILED:
                        return True
                return False
            case ScheduledSyncRunQuotaStatus.DONE:
                return next_ == ScheduledSyncRunQuotaStatus.FAILED
        return False

    def move_to(self, next_: ScheduledSyncRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled sync run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> ScheduledSyncRunQuota:
        return ScheduledSyncRunQuota(
            code=self.code,
            title=self.title,
            channel=self.channel,
            window_days=self.window_days,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_sync_run_quota(code: str, title: str) -> ScheduledSyncRunQuota:
    """Starts a scheduled sync run quota in status new."""
    return ScheduledSyncRunQuota(
        code=code,
        title=title,
        channel="",
        window_days=0,
        description="",
        status=ScheduledSyncRunQuotaStatus.NEW,
    )


class ScheduledSyncRunQuotaRule(Protocol):
    """A rule a scheduled sync run quota must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSyncRunQuota) -> list[str]: ...


@dataclass
class ScheduledSyncRunQuotaRequiredDescriptionRule:
    message: str

    def check(self, item: ScheduledSyncRunQuota) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSyncRunQuotaRequiredChannelRule:
    message: str

    def check(self, item: ScheduledSyncRunQuota) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSyncRunQuotaCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledSyncRunQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSyncRunQuotaValidator:
    """Runs every rule of a scheduled sync run quota."""

    rules: list[ScheduledSyncRunQuotaRule]

    def validate(self, item: ScheduledSyncRunQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledSyncRunQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSyncRunQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_sync_run_quota_validator() -> ScheduledSyncRunQuotaValidator:
    return ScheduledSyncRunQuotaValidator(
        rules=[ScheduledSyncRunQuotaRequiredDescriptionRule(message="scheduled sync run quota needs an entry"), ScheduledSyncRunQuotaRequiredChannelRule(message="scheduled sync run quota needs an entry"), ScheduledSyncRunQuotaCodeLengthRule(max_length=64)],
    )


def classify_scheduled_sync_run_quota(score: float) -> str:
    """Names the band a scheduled sync run quota score falls in."""
    if score < 24.6:
        return "watch"
    if score < 44.6:
        return "medium"
    if score < 98.3:
        return "critical"
    return "ok"


def scheduled_sync_run_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80884.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80884.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_scheduled_sync_run_quota_code(code: str) -> str:
    """Puts a scheduled sync run quota code in its canonical SSRQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSRQ-"):
        return clean
    return f"SSRQ-{clean.replace(' ', '-')}"


def probe_scheduled_sync_run_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-sync-run-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
