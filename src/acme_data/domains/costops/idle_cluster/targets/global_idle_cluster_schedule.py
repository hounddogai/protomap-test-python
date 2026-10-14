"""Global idle cluster schedules: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalIdleClusterScheduleStatus(StrEnum):
    """Where a global idle cluster schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalIdleClusterSchedule:
    """The record of a global idle cluster schedule and its current status."""

    code: str
    name: str
    threshold: float
    weight: float
    source: str
    priority: int
    limit: int
    checksum: str
    locale: str
    status: GlobalIdleClusterScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalIdleClusterScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalIdleClusterScheduleStatus) -> bool:
        match self.status:
            case GlobalIdleClusterScheduleStatus.REQUESTED:
                return next_ == GlobalIdleClusterScheduleStatus.REVOKED
            case GlobalIdleClusterScheduleStatus.GRANTED:
                match next_:
                    case GlobalIdleClusterScheduleStatus.EXPIRED:
                        return True
                return False
            case GlobalIdleClusterScheduleStatus.REVOKED:
                return next_ == GlobalIdleClusterScheduleStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalIdleClusterScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global idle cluster schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(self.threshold + self.weight, 2)

    def copy(self) -> GlobalIdleClusterSchedule:
        return GlobalIdleClusterSchedule(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            weight=self.weight,
            source=self.source,
            priority=self.priority,
            limit=self.limit,
            checksum=self.checksum,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_idle_cluster_schedule(code: str, name: str) -> GlobalIdleClusterSchedule:
    """Starts a global idle cluster schedule in status requested."""
    return GlobalIdleClusterSchedule(
        code=code,
        name=name,
        threshold=0.0,
        weight=0.0,
        source="",
        priority=0,
        limit=0,
        checksum="",
        locale="",
        status=GlobalIdleClusterScheduleStatus.REQUESTED,
    )


class GlobalIdleClusterScheduleRule(Protocol):
    """A rule a global idle cluster schedule must pass. Check returns its problems, or none."""

    def check(self, item: GlobalIdleClusterSchedule) -> list[str]: ...


@dataclass
class GlobalIdleClusterScheduleRequiredChecksumRule:
    message: str

    def check(self, item: GlobalIdleClusterSchedule) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalIdleClusterScheduleChecksumLengthRule:
    max_length: int

    def check(self, item: GlobalIdleClusterSchedule) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalIdleClusterScheduleSourceLengthRule:
    max_length: int

    def check(self, item: GlobalIdleClusterSchedule) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalIdleClusterScheduleValidator:
    """Runs every rule of a global idle cluster schedule."""

    rules: list[GlobalIdleClusterScheduleRule]

    def validate(self, item: GlobalIdleClusterSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalIdleClusterSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalIdleClusterSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_idle_cluster_schedule_validator() -> GlobalIdleClusterScheduleValidator:
    return GlobalIdleClusterScheduleValidator(
        rules=[GlobalIdleClusterScheduleRequiredChecksumRule(message="global idle cluster schedule needs this field"), GlobalIdleClusterScheduleChecksumLengthRule(max_length=32), GlobalIdleClusterScheduleSourceLengthRule(max_length=32)],
    )


@dataclass
class GlobalIdleClusterScheduleReport:
    """Totals of global idle cluster schedules by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_global_idle_cluster_schedule_report(
    title: str,
    items: list[GlobalIdleClusterSchedule],
    clock: Clock,
) -> GlobalIdleClusterScheduleReport:
    groups: dict[str, list[GlobalIdleClusterSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalIdleClusterSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return GlobalIdleClusterScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_idle_cluster_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_global_idle_cluster_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-idle-cluster-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def global_idle_cluster_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_global_idle_cluster_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
