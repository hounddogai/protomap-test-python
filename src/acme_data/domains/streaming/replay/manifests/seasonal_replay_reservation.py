"""Seasonal replay reservations: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalReplayReservationStatus(StrEnum):
    """Where a seasonal replay reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalReplayReservation:
    """One seasonal replay reservation, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    channel: str
    label: str
    sequence: int
    maximum: float
    status: SeasonalReplayReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalReplayReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalReplayReservationStatus) -> bool:
        match self.status:
            case SeasonalReplayReservationStatus.REQUESTED:
                match next_:
                    case SeasonalReplayReservationStatus.REVOKED | SeasonalReplayReservationStatus.EXPIRED:
                        return True
                return False
            case SeasonalReplayReservationStatus.GRANTED:
                return next_ == SeasonalReplayReservationStatus.REVOKED or next_ == SeasonalReplayReservationStatus.EXPIRED
            case SeasonalReplayReservationStatus.REVOKED:
                match next_:
                    case SeasonalReplayReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalReplayReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal replay reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal replay reservation'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.sample_rate * float(self.sequence), 2)

    def copy(self) -> SeasonalReplayReservation:
        return SeasonalReplayReservation(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            channel=self.channel,
            label=self.label,
            sequence=self.sequence,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_replay_reservation(code: str, title: str) -> SeasonalReplayReservation:
    """Starts a seasonal replay reservation in status requested."""
    return SeasonalReplayReservation(
        code=code,
        title=title,
        sample_rate=0.0,
        channel="",
        label="",
        sequence=0,
        maximum=0.0,
        status=SeasonalReplayReservationStatus.REQUESTED,
    )


class SeasonalReplayReservationRule(Protocol):
    """A rule a seasonal replay reservation must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalReplayReservation) -> list[str]: ...


@dataclass
class SeasonalReplayReservationChannelLengthRule:
    max_length: int

    def check(self, item: SeasonalReplayReservation) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalReplayReservationCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalReplayReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalReplayReservationRequiredCodeRule:
    message: str

    def check(self, item: SeasonalReplayReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalReplayReservationValidator:
    """Runs every rule of a seasonal replay reservation."""

    rules: list[SeasonalReplayReservationRule]

    def validate(self, item: SeasonalReplayReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalReplayReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalReplayReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_replay_reservation_validator() -> SeasonalReplayReservationValidator:
    return SeasonalReplayReservationValidator(
        rules=[SeasonalReplayReservationChannelLengthRule(max_length=255), SeasonalReplayReservationCodeLengthRule(max_length=86400), SeasonalReplayReservationRequiredCodeRule(message="seasonal replay reservation needs a value")],
    )


class SeasonalReplayReservationAdjuster(Protocol):
    """One step of the seasonal replay reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalReplayReservation, value: float) -> float: ...


@dataclass
class MinimumSeasonalReplayReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalReplayReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedSeasonalReplayReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalReplayReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalReplayReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalReplayReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelSeasonalReplayReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: SeasonalReplayReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalReplayReservationSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: SeasonalReplayReservation, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class SeasonalReplayReservationEngine:
    """Runs the seasonal replay reservation steps in order and keeps a trace of each."""

    steps: list[SeasonalReplayReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalReplayReservation) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalReplayReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_replay_reservation_engine(flags: Registry) -> SeasonalReplayReservationEngine:
    return SeasonalReplayReservationEngine(
        steps=[MinimumSeasonalReplayReservationAdjuster(minimum=19.2), FlaggedSeasonalReplayReservationAdjuster(flags=flags, flag="seasonal-replay-reservation-scheduled", percent=-5.1), CapSeasonalReplayReservationAdjuster(cap=14071.0), ChannelSeasonalReplayReservationAdjuster(factors={"online": 0.81, "retail": 1.05}), SeasonalReplayReservationSampleRateOffsetAdjuster(weight=1.17)],
        trace=[],
        floor=1.6,
        ceiling=23854.4,
    )


def seasonal_replay_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47296.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47296.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_replay_reservation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_seasonal_replay_reservation_code(code: str) -> str:
    """Puts a seasonal replay reservation code in its canonical SRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRR-"):
        return clean
    return f"SRR-{clean.replace(' ', '-')}"
