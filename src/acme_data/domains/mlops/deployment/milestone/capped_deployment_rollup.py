"""Capped deployment rollups: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedDeploymentRollupStatus(StrEnum):
    """Where a capped deployment rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedDeploymentRollup:
    """The record of a capped deployment rollup and its current status."""

    code: str
    title: str
    archived: bool
    description: str
    expires_at: int
    grace_days: int
    batch_size: int
    retries: int
    model_id: str
    ends_at: int
    status: CappedDeploymentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDeploymentRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedDeploymentRollupStatus) -> bool:
        match self.status:
            case CappedDeploymentRollupStatus.IDLE:
                match next_:
                    case CappedDeploymentRollupStatus.WARMING | CappedDeploymentRollupStatus.DRAINING:
                        return True
                return False
            case CappedDeploymentRollupStatus.WARMING:
                match next_:
                    case CappedDeploymentRollupStatus.READY:
                        return True
                return False
            case CappedDeploymentRollupStatus.READY:
                return next_ == CappedDeploymentRollupStatus.STOPPED
            case CappedDeploymentRollupStatus.DRAINING:
                return next_ == CappedDeploymentRollupStatus.STOPPED
        return False

    def move_to(self, next_: CappedDeploymentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped deployment rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'capped deployment rollup'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.retries) - float(self.batch_size), 2)

    def copy(self) -> CappedDeploymentRollup:
        return CappedDeploymentRollup(
            code=self.code,
            title=self.title,
            archived=self.archived,
            description=self.description,
            expires_at=self.expires_at,
            grace_days=self.grace_days,
            batch_size=self.batch_size,
            retries=self.retries,
            model_id=self.model_id,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_deployment_rollup(code: str, title: str) -> CappedDeploymentRollup:
    """Starts a capped deployment rollup in status idle."""
    return CappedDeploymentRollup(
        code=code,
        title=title,
        archived=False,
        description="",
        expires_at=0,
        grace_days=0,
        batch_size=0,
        retries=0,
        model_id="",
        ends_at=0,
        status=CappedDeploymentRollupStatus.IDLE,
    )


class CappedDeploymentRollupRule(Protocol):
    """A rule a capped deployment rollup must pass. Check returns its problems, or none."""

    def check(self, item: CappedDeploymentRollup) -> list[str]: ...


@dataclass
class CappedDeploymentRollupRequiredDescriptionRule:
    message: str

    def check(self, item: CappedDeploymentRollup) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeploymentRollupArchivedGuardRule:
    limit: int

    def check(self, item: CappedDeploymentRollup) -> list[str]:
        if item.archived and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class CappedDeploymentRollupModelIdLengthRule:
    max_length: int

    def check(self, item: CappedDeploymentRollup) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDeploymentRollupTitleLengthRule:
    max_length: int

    def check(self, item: CappedDeploymentRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDeploymentRollupRequiredModelIdRule:
    message: str

    def check(self, item: CappedDeploymentRollup) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeploymentRollupRequiredTitleRule:
    message: str

    def check(self, item: CappedDeploymentRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeploymentRollupValidator:
    """Runs every rule of a capped deployment rollup."""

    rules: list[CappedDeploymentRollupRule]

    def validate(self, item: CappedDeploymentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedDeploymentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDeploymentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_deployment_rollup_validator() -> CappedDeploymentRollupValidator:
    return CappedDeploymentRollupValidator(
        rules=[CappedDeploymentRollupRequiredDescriptionRule(message="capped deployment rollup needs this field"), CappedDeploymentRollupArchivedGuardRule(limit=80), CappedDeploymentRollupModelIdLengthRule(max_length=3600), CappedDeploymentRollupTitleLengthRule(max_length=64), CappedDeploymentRollupRequiredModelIdRule(message="capped deployment rollup needs an entry"), CappedDeploymentRollupRequiredTitleRule(message="capped deployment rollup needs this field")],
    )


@dataclass
class CappedDeploymentRollupReport:
    """Totals of capped deployment rollups by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_capped_deployment_rollup_report(
    title: str,
    items: list[CappedDeploymentRollup],
    clock: Clock,
) -> CappedDeploymentRollupReport:
    groups: dict[str, list[CappedDeploymentRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedDeploymentRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return CappedDeploymentRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_deployment_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_deployment_rollup_code(code: str) -> str:
    """Puts a capped deployment rollup code in its canonical CDR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CDR-"):
        return clean
    return f"CDR-{clean.replace(' ', '-')}"


def capped_deployment_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_capped_deployment_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
