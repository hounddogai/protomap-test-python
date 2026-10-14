"""Rolling replay digests: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingReplayDigestStatus(StrEnum):
    """Where a rolling replay digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingReplayDigest:
    """A rolling replay digest as the replay team keeps it."""

    code: str
    name: str
    segment: str
    margin: float
    tags: list[str]
    status: RollingReplayDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingReplayDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingReplayDigestStatus) -> bool:
        match self.status:
            case RollingReplayDigestStatus.IDLE:
                match next_:
                    case RollingReplayDigestStatus.WARMING:
                        return True
                return False
            case RollingReplayDigestStatus.WARMING:
                match next_:
                    case RollingReplayDigestStatus.READY | RollingReplayDigestStatus.STOPPED:
                        return True
                return False
            case RollingReplayDigestStatus.READY:
                return next_ == RollingReplayDigestStatus.DRAINING or next_ == RollingReplayDigestStatus.STOPPED
            case RollingReplayDigestStatus.DRAINING:
                return next_ == RollingReplayDigestStatus.STOPPED
        return False

    def move_to(self, next_: RollingReplayDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling replay digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> RollingReplayDigest:
        return RollingReplayDigest(
            code=self.code,
            name=self.name,
            segment=self.segment,
            margin=self.margin,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_replay_digest(code: str, name: str) -> RollingReplayDigest:
    """Starts a rolling replay digest in status idle."""
    return RollingReplayDigest(
        code=code,
        name=name,
        segment="",
        margin=0.0,
        tags=[],
        status=RollingReplayDigestStatus.IDLE,
    )


class RollingReplayDigestRule(Protocol):
    """A rule a rolling replay digest must pass. Check returns its problems, or none."""

    def check(self, item: RollingReplayDigest) -> list[str]: ...


@dataclass
class RollingReplayDigestMarginRangeRule:
    min: float
    max: float

    def check(self, item: RollingReplayDigest) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class RollingReplayDigestSegmentLengthRule:
    max_length: int

    def check(self, item: RollingReplayDigest) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingReplayDigestCodePrefixRule:
    prefix: str

    def check(self, item: RollingReplayDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingReplayDigestValidator:
    """Runs every rule of a rolling replay digest."""

    rules: list[RollingReplayDigestRule]

    def validate(self, item: RollingReplayDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingReplayDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingReplayDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_replay_digest_validator() -> RollingReplayDigestValidator:
    return RollingReplayDigestValidator(
        rules=[RollingReplayDigestMarginRangeRule(min=9.5, max=4985.0), RollingReplayDigestSegmentLengthRule(max_length=86400), RollingReplayDigestCodePrefixRule(prefix="ACM")],
    )


class RollingReplayDigestFactor(Protocol):
    """One step of the rolling replay digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingReplayDigest, value: float) -> float: ...


@dataclass
class CapRollingReplayDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingReplayDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRollingReplayDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingReplayDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRollingReplayDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingReplayDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingReplayDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingReplayDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRollingReplayDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingReplayDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingReplayDigestEngine:
    """Runs the rolling replay digest steps in order and keeps a trace of each."""

    steps: list[RollingReplayDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingReplayDigest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingReplayDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_replay_digest_engine(flags: Registry) -> RollingReplayDigestEngine:
    return RollingReplayDigestEngine(
        steps=[CapRollingReplayDigestAdjuster(cap=32661.0), MinimumRollingReplayDigestAdjuster(minimum=49.4), RoundingRollingReplayDigestAdjuster(step=0.05), PercentRollingReplayDigestAdjuster(percent=-5.1), FlaggedRollingReplayDigestAdjuster(flags=flags, flag="rolling-replay-digest-pending", percent=-2.2)],
        trace=[],
        floor=2.4,
        ceiling=26840.8,
    )


@dataclass
class RollingReplayDigestReport:
    """Totals of rolling replay digests by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_rolling_replay_digest_report(
    title: str,
    items: list[RollingReplayDigest],
    clock: Clock,
) -> RollingReplayDigestReport:
    groups: dict[str, list[RollingReplayDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingReplayDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RollingReplayDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rolling_replay_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rolling_replay_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-replay-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_rolling_replay_digest(score: float) -> str:
    """Names the band a rolling replay digest score falls in."""
    if score < 3.1:
        return "minimal"
    if score < 16.1:
        return "critical"
    if score < 47.3:
        return "high"
    return "watch"


def rolling_replay_digest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
