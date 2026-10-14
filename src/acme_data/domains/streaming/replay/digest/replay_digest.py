"""Replay digests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayDigestStatus(StrEnum):
    """Where a replay digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ReplayDigest:
    """One replay digest, with what the planners need to act on it."""

    code: str
    title: str
    unit: str
    accuracy: float
    threshold: float
    status: ReplayDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ReplayDigestStatus) -> bool:
        match self.status:
            case ReplayDigestStatus.PROPOSED:
                return next_ == ReplayDigestStatus.APPROVED
            case ReplayDigestStatus.APPROVED:
                return next_ == ReplayDigestStatus.REJECTED or next_ == ReplayDigestStatus.WITHDRAWN
            case ReplayDigestStatus.REJECTED:
                return next_ == ReplayDigestStatus.WITHDRAWN
        return False

    def move_to(self, next_: ReplayDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_exposure(self) -> float:
        return round(self.accuracy - self.threshold, 2)

    def copy(self) -> ReplayDigest:
        return ReplayDigest(
            code=self.code,
            title=self.title,
            unit=self.unit,
            accuracy=self.accuracy,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_replay_digest(code: str, title: str) -> ReplayDigest:
    """Starts a replay digest in status proposed."""
    return ReplayDigest(
        code=code,
        title=title,
        unit="",
        accuracy=0.0,
        threshold=0.0,
        status=ReplayDigestStatus.PROPOSED,
    )


class ReplayDigestRule(Protocol):
    """A rule a replay digest must pass. Check returns its problems, or none."""

    def check(self, item: ReplayDigest) -> list[str]: ...


@dataclass
class ReplayDigestCodePrefixRule:
    prefix: str

    def check(self, item: ReplayDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ReplayDigestAllowedUnitRule:
    allowed: list[str]

    def check(self, item: ReplayDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is inconsistent"]
        return []


@dataclass
class ReplayDigestRequiredCodeRule:
    message: str

    def check(self, item: ReplayDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayDigestValidator:
    """Runs every rule of a replay digest."""

    rules: list[ReplayDigestRule]

    def validate(self, item: ReplayDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_digest_validator() -> ReplayDigestValidator:
    return ReplayDigestValidator(
        rules=[ReplayDigestCodePrefixRule(prefix="X"), ReplayDigestAllowedUnitRule(allowed=[]), ReplayDigestRequiredCodeRule(message="replay digest needs a value")],
    )


class ReplayDigestFactor(Protocol):
    """One step of the replay digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayDigest, value: float) -> float: ...


@dataclass
class PercentReplayDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedReplayDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapReplayDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitReplayDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ReplayDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumReplayDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ReplayDigestAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: ReplayDigest, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class ReplayDigestEngine:
    """Runs the replay digest steps in order and keeps a trace of each."""

    steps: list[ReplayDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ReplayDigest) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_replay_digest_engine(flags: Registry) -> ReplayDigestEngine:
    return ReplayDigestEngine(
        steps=[PercentReplayDigestAdjuster(percent=23.8), FlaggedReplayDigestAdjuster(flags=flags, flag="replay-digest-rolling", percent=-1.8), CapReplayDigestAdjuster(cap=40597.0), UnitReplayDigestAdjuster(factors={"south": 1.0, "online": 1.16}), MinimumReplayDigestAdjuster(minimum=3.5), ReplayDigestAccuracyOffsetAdjuster(weight=1.34)],
        trace=[],
        floor=4.7,
        ceiling=34231.6,
    )


@dataclass
class ReplayDigestView:
    """How screens and exports show a replay digest."""

    code: str
    title: str
    unit: str
    accuracy: str
    threshold: str
    status_label: str


def to_replay_digest_view(item: ReplayDigest) -> ReplayDigestView:
    return ReplayDigestView(
        code=item.code,
        title=item.title,
        unit=item.unit,
        accuracy=format(item.accuracy, ".2f"),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_replay_digest_views(items: list[ReplayDigest]) -> list[ReplayDigestView]:
    views: list[ReplayDigestView] = []
    for item in items:
        views.append(to_replay_digest_view(item))
    return views


def sum_replay_digest_view(view: ReplayDigestView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_threshold = float(view.threshold)
    return parsed_accuracy + parsed_threshold


@dataclass
class ReplayDigestReport:
    """Totals of replay digests by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_replay_digest_report(title: str, items: list[ReplayDigest], clock: Clock) -> ReplayDigestReport:
    groups: dict[str, list[ReplayDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ReplayDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return ReplayDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_replay_digest_code(code: str) -> str:
    """Puts a replay digest code in its canonical RD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RD-"):
        return clean
    return f"RD-{clean.replace(' ', '-')}"


def classify_replay_digest(score: float) -> str:
    """Names the band a replay digest score falls in."""
    if score < 16.6:
        return "watch"
    if score < 18.3:
        return "ok"
    if score < 21.4:
        return "low"
    if score < 95.4:
        return "critical"
    return "minimal"
