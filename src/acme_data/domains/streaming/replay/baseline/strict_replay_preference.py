"""Strict replay preferences: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictReplayPreferenceStatus(StrEnum):
    """Where a strict replay preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictReplayPreference:
    """The record of a strict replay preference and its current status."""

    code: str
    name: str
    rate: float
    expires_at: int
    summary: str
    status: StrictReplayPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictReplayPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictReplayPreferenceStatus) -> bool:
        match self.status:
            case StrictReplayPreferenceStatus.REQUESTED:
                match next_:
                    case StrictReplayPreferenceStatus.GRANTED | StrictReplayPreferenceStatus.EXPIRED:
                        return True
                return False
            case StrictReplayPreferenceStatus.GRANTED:
                match next_:
                    case StrictReplayPreferenceStatus.REVOKED | StrictReplayPreferenceStatus.EXPIRED:
                        return True
                return False
            case StrictReplayPreferenceStatus.REVOKED:
                match next_:
                    case StrictReplayPreferenceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictReplayPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict replay preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_value(self) -> float:
        return round(float(self.expires_at) + self.rate, 2)

    def copy(self) -> StrictReplayPreference:
        return StrictReplayPreference(
            code=self.code,
            name=self.name,
            rate=self.rate,
            expires_at=self.expires_at,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_replay_preference(code: str, name: str) -> StrictReplayPreference:
    """Starts a strict replay preference in status requested."""
    return StrictReplayPreference(
        code=code,
        name=name,
        rate=0.0,
        expires_at=0,
        summary="",
        status=StrictReplayPreferenceStatus.REQUESTED,
    )


class StrictReplayPreferenceRule(Protocol):
    """A rule a strict replay preference must pass. Check returns its problems, or none."""

    def check(self, item: StrictReplayPreference) -> list[str]: ...


@dataclass
class StrictReplayPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: StrictReplayPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictReplayPreferenceRequiredSummaryRule:
    message: str

    def check(self, item: StrictReplayPreference) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictReplayPreferenceNameLengthRule:
    max_length: int

    def check(self, item: StrictReplayPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictReplayPreferenceValidator:
    """Runs every rule of a strict replay preference."""

    rules: list[StrictReplayPreferenceRule]

    def validate(self, item: StrictReplayPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictReplayPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictReplayPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_replay_preference_validator() -> StrictReplayPreferenceValidator:
    return StrictReplayPreferenceValidator(
        rules=[StrictReplayPreferenceCodePrefixRule(prefix="ACM"), StrictReplayPreferenceRequiredSummaryRule(message="strict replay preference needs an entry"), StrictReplayPreferenceNameLengthRule(max_length=1000)],
    )


@dataclass
class StrictReplayPreferenceReport:
    """Totals of strict replay preferences by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_strict_replay_preference_report(
    title: str,
    items: list[StrictReplayPreference],
    clock: Clock,
) -> StrictReplayPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictReplayPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_replay_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def strict_replay_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_strict_replay_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-replay-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
