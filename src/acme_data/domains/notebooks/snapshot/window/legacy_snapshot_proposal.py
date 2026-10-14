"""Legacy snapshot proposals: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LegacySnapshotProposalStatus(StrEnum):
    """Where a legacy snapshot proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacySnapshotProposal:
    """The record of a legacy snapshot proposal and its current status."""

    code: str
    title: str
    pinned: bool
    drift: float
    channel: str
    archived: bool
    minimum: float
    reviewer: str
    status: LegacySnapshotProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacySnapshotProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacySnapshotProposalStatus) -> bool:
        match self.status:
            case LegacySnapshotProposalStatus.IDLE:
                return next_ == LegacySnapshotProposalStatus.DRAINING
            case LegacySnapshotProposalStatus.WARMING:
                return next_ == LegacySnapshotProposalStatus.READY
            case LegacySnapshotProposalStatus.READY:
                return next_ == LegacySnapshotProposalStatus.STOPPED
            case LegacySnapshotProposalStatus.DRAINING:
                match next_:
                    case LegacySnapshotProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacySnapshotProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy snapshot proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_volume(self) -> float:
        return round(self.drift - self.minimum, 2)

    def copy(self) -> LegacySnapshotProposal:
        return LegacySnapshotProposal(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            drift=self.drift,
            channel=self.channel,
            archived=self.archived,
            minimum=self.minimum,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_snapshot_proposal(code: str, title: str) -> LegacySnapshotProposal:
    """Starts a legacy snapshot proposal in status idle."""
    return LegacySnapshotProposal(
        code=code,
        title=title,
        pinned=False,
        drift=0.0,
        channel="",
        archived=False,
        minimum=0.0,
        reviewer="",
        status=LegacySnapshotProposalStatus.IDLE,
    )


class LegacySnapshotProposalRule(Protocol):
    """A rule a legacy snapshot proposal must pass. Check returns its problems, or none."""

    def check(self, item: LegacySnapshotProposal) -> list[str]: ...


@dataclass
class LegacySnapshotProposalRequiredCodeRule:
    message: str

    def check(self, item: LegacySnapshotProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacySnapshotProposalCodePrefixRule:
    prefix: str

    def check(self, item: LegacySnapshotProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacySnapshotProposalAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacySnapshotProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class LegacySnapshotProposalCodeLengthRule:
    max_length: int

    def check(self, item: LegacySnapshotProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacySnapshotProposalPinnedGuardRule:
    limit: float

    def check(self, item: LegacySnapshotProposal) -> list[str]:
        if item.pinned and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LegacySnapshotProposalReviewerLengthRule:
    max_length: int

    def check(self, item: LegacySnapshotProposal) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacySnapshotProposalValidator:
    """Runs every rule of a legacy snapshot proposal."""

    rules: list[LegacySnapshotProposalRule]

    def validate(self, item: LegacySnapshotProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacySnapshotProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacySnapshotProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_snapshot_proposal_validator() -> LegacySnapshotProposalValidator:
    return LegacySnapshotProposalValidator(
        rules=[LegacySnapshotProposalRequiredCodeRule(message="legacy snapshot proposal needs this field"), LegacySnapshotProposalCodePrefixRule(prefix="REF"), LegacySnapshotProposalAllowedTitleRule(allowed=["pending"]), LegacySnapshotProposalCodeLengthRule(max_length=16), LegacySnapshotProposalPinnedGuardRule(limit=4.6), LegacySnapshotProposalReviewerLengthRule(max_length=32)],
    )


class LegacySnapshotProposalAdjuster(Protocol):
    """One step of the legacy snapshot proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacySnapshotProposal, value: float) -> float: ...


@dataclass
class ChannelLegacySnapshotProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LegacySnapshotProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacySnapshotProposalMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: LegacySnapshotProposal, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class RoundingLegacySnapshotProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacySnapshotProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLegacySnapshotProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacySnapshotProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacySnapshotProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacySnapshotProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacySnapshotProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacySnapshotProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacySnapshotProposalEngine:
    """Runs the legacy snapshot proposal steps in order and keeps a trace of each."""

    steps: list[LegacySnapshotProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacySnapshotProposal) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacySnapshotProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_snapshot_proposal_engine(flags: Registry) -> LegacySnapshotProposalEngine:
    return LegacySnapshotProposalEngine(
        steps=[ChannelLegacySnapshotProposalAdjuster(factors={"west": 1.19, "online": 0.7, "south": 1.26}), LegacySnapshotProposalMinimumOffsetAdjuster(weight=1.16), RoundingLegacySnapshotProposalAdjuster(step=0.5), PercentLegacySnapshotProposalAdjuster(percent=-24.7), TieredLegacySnapshotProposalAdjuster(bounds=[1396.0, 2927.0, 4510.0, 9440.0], rates=[1.16, 0.91, 1.05, 1.02]), FlaggedLegacySnapshotProposalAdjuster(flags=flags, flag="legacy-snapshot-proposal-rolling", percent=-6.1)],
        trace=[],
        floor=1.4,
        ceiling=80204.4,
    )


def merge_legacy_snapshot_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_legacy_snapshot_proposal(score: float) -> str:
    """Names the band a legacy snapshot proposal score falls in."""
    if score < 47.6:
        return "medium"
    if score < 65.4:
        return "low"
    return "ok"
