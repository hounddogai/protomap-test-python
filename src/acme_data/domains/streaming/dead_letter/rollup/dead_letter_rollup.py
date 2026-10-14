"""Dead letter rollups: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.template.consumer_lag_agreement import (
    normalize_consumer_lag_agreement_code,
)
from acme_data.domains.streaming.consumer_lag.template.weighted_consumer_lag_template import (
    WeightedConsumerLagTemplate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeadLetterRollupStatus(StrEnum):
    """Where a dead letter rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DeadLetterRollup:
    """One dead letter rollup, with what the planners need to act on it."""

    code: str
    title: str
    sequence: int
    ceiling: float
    channel: str
    source: str
    reviewer: str
    status: DeadLetterRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterRollupStatus) -> bool:
        match self.status:
            case DeadLetterRollupStatus.REQUESTED:
                return next_ == DeadLetterRollupStatus.GRANTED
            case DeadLetterRollupStatus.GRANTED:
                return next_ == DeadLetterRollupStatus.EXPIRED
            case DeadLetterRollupStatus.REVOKED:
                match next_:
                    case DeadLetterRollupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(float(self.sequence) - self.ceiling, 2)

    def copy(self) -> DeadLetterRollup:
        return DeadLetterRollup(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            ceiling=self.ceiling,
            channel=self.channel,
            source=self.source,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_dead_letter_rollup(code: str, title: str) -> DeadLetterRollup:
    """Starts a dead letter rollup in status requested."""
    return DeadLetterRollup(
        code=code,
        title=title,
        sequence=0,
        ceiling=0.0,
        channel="",
        source="",
        reviewer="",
        status=DeadLetterRollupStatus.REQUESTED,
    )


class DeadLetterRollupRule(Protocol):
    """A rule a dead letter rollup must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterRollup) -> list[str]: ...


@dataclass
class DeadLetterRollupCeilingRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterRollup) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterRollupAllowedChannelRule:
    allowed: list[str]

    def check(self, item: DeadLetterRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is duplicated"]
        return []


@dataclass
class DeadLetterRollupTitleLengthRule:
    max_length: int

    def check(self, item: DeadLetterRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterRollupCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterRollupRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterRollupValidator:
    """Runs every rule of a dead letter rollup."""

    rules: list[DeadLetterRollupRule]

    def validate(self, item: DeadLetterRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_rollup_validator() -> DeadLetterRollupValidator:
    return DeadLetterRollupValidator(
        rules=[DeadLetterRollupCeilingRangeRule(min=5.3, max=4125.6), DeadLetterRollupAllowedChannelRule(allowed=["pending", "fallback", "tiered"]), DeadLetterRollupTitleLengthRule(max_length=64), DeadLetterRollupCodePrefixRule(prefix="REF"), DeadLetterRollupRequiredCodeRule(message="dead letter rollup needs this field")],
    )


@dataclass
class DeadLetterRollupReport:
    """Totals of dead letter rollups by channel."""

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


def build_dead_letter_rollup_report(
    title: str,
    items: list[DeadLetterRollup],
    clock: Clock,
) -> DeadLetterRollupReport:
    groups: dict[str, list[DeadLetterRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeadLetterRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return DeadLetterRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_dead_letter_rollup_code(code: str) -> str:
    """Puts a dead letter rollup code in its canonical DLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLR-"):
        return clean
    return f"DLR-{clean.replace(' ', '-')}"


def dead_letter_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_dead_letter_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_dead_letter_rollup(score: float) -> str:
    """Names the band a dead letter rollup score falls in."""
    if score < 1.2:
        return "ok"
    if score < 26.5:
        return "elevated"
    return "minimal"


def summarize_weighted_consumer_lag_templates_for_rollup(
    items: list[WeightedConsumerLagTemplate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_dead_letter_rollups_from_template(items: list[WeightedConsumerLagTemplate]) -> list[DeadLetterRollup]:
    out: list[DeadLetterRollup] = []
    for item in items:
        derived = new_dead_letter_rollup(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_dead_letter_rollup(item: DeadLetterRollup) -> str:
    return normalize_consumer_lag_agreement_code(item.code)
