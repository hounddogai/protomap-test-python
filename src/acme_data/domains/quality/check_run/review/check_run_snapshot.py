"""Check run snapshots: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CheckRunSnapshotStatus(StrEnum):
    """Where a check run snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CheckRunSnapshot:
    """One check run snapshot, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    created_at: int
    row_count: int
    approved: bool
    contact_email: str
    status: CheckRunSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CheckRunSnapshotStatus) -> bool:
        match self.status:
            case CheckRunSnapshotStatus.IDLE:
                match next_:
                    case CheckRunSnapshotStatus.DRAINING | CheckRunSnapshotStatus.STOPPED:
                        return True
                return False
            case CheckRunSnapshotStatus.WARMING:
                return next_ == CheckRunSnapshotStatus.READY
            case CheckRunSnapshotStatus.READY:
                return next_ == CheckRunSnapshotStatus.DRAINING or next_ == CheckRunSnapshotStatus.STOPPED
            case CheckRunSnapshotStatus.DRAINING:
                return next_ == CheckRunSnapshotStatus.STOPPED
        return False

    def move_to(self, next_: CheckRunSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_total(self) -> float:
        return round(float(self.row_count) * float(self.created_at), 2)

    def copy(self) -> CheckRunSnapshot:
        return CheckRunSnapshot(
            code=self.code,
            name=self.name,
            channel=self.channel,
            created_at=self.created_at,
            row_count=self.row_count,
            approved=self.approved,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_check_run_snapshot(code: str, name: str) -> CheckRunSnapshot:
    """Starts a check run snapshot in status idle."""
    return CheckRunSnapshot(
        code=code,
        name=name,
        channel="",
        created_at=0,
        row_count=0,
        approved=False,
        contact_email="",
        status=CheckRunSnapshotStatus.IDLE,
    )


class CheckRunSnapshotRule(Protocol):
    """A rule a check run snapshot must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunSnapshot) -> list[str]: ...


@dataclass
class CheckRunSnapshotAllowedNameRule:
    allowed: list[str]

    def check(self, item: CheckRunSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class CheckRunSnapshotContactEmailLengthRule:
    max_length: int

    def check(self, item: CheckRunSnapshot) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunSnapshotRequiredNameRule:
    message: str

    def check(self, item: CheckRunSnapshot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunSnapshotRequiredCodeRule:
    message: str

    def check(self, item: CheckRunSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunSnapshotRequiredContactEmailRule:
    message: str

    def check(self, item: CheckRunSnapshot) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunSnapshotValidator:
    """Runs every rule of a check run snapshot."""

    rules: list[CheckRunSnapshotRule]

    def validate(self, item: CheckRunSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_snapshot_validator() -> CheckRunSnapshotValidator:
    return CheckRunSnapshotValidator(
        rules=[CheckRunSnapshotAllowedNameRule(allowed=["strict", "weighted"]), CheckRunSnapshotContactEmailLengthRule(max_length=16), CheckRunSnapshotRequiredNameRule(message="check run snapshot needs an entry"), CheckRunSnapshotCodeLengthRule(max_length=3600), CheckRunSnapshotRequiredCodeRule(message="check run snapshot needs this field"), CheckRunSnapshotRequiredContactEmailRule(message="check run snapshot needs a value")],
    )


@dataclass
class CheckRunSnapshotReport:
    """Totals of check run snapshots by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_check_run_snapshot_report(
    title: str,
    items: list[CheckRunSnapshot],
    clock: Clock,
) -> CheckRunSnapshotReport:
    groups: dict[str, list[CheckRunSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CheckRunSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return CheckRunSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_check_run_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def check_run_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_check_run_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def check_run_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
