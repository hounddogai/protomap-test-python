"""Dead letter preferences: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.reservation.dead_letter_baseline import DeadLetterBaseline
from acme_data.domains.streaming.dead_letter.reservation.dead_letter_reservation import (
    normalize_dead_letter_reservation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeadLetterPreferenceStatus(StrEnum):
    """Where a dead letter preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeadLetterPreference:
    """One dead letter preference, with what the planners need to act on it."""

    code: str
    label: str
    bytes_scanned: int
    score: float
    segment: str
    weight: float
    checksum: str
    status: DeadLetterPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterPreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeadLetterPreferenceStatus) -> bool:
        match self.status:
            case DeadLetterPreferenceStatus.PROPOSED:
                return next_ == DeadLetterPreferenceStatus.WITHDRAWN
            case DeadLetterPreferenceStatus.APPROVED:
                return next_ == DeadLetterPreferenceStatus.REJECTED or next_ == DeadLetterPreferenceStatus.WITHDRAWN
            case DeadLetterPreferenceStatus.REJECTED:
                return next_ == DeadLetterPreferenceStatus.WITHDRAWN
        return False

    def move_to(self, next_: DeadLetterPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.bytes_scanned) * self.score, 2)

    def copy(self) -> DeadLetterPreference:
        return DeadLetterPreference(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            score=self.score,
            segment=self.segment,
            weight=self.weight,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_dead_letter_preference(code: str, label: str) -> DeadLetterPreference:
    """Starts a dead letter preference in status proposed."""
    return DeadLetterPreference(
        code=code,
        label=label,
        bytes_scanned=0,
        score=0.0,
        segment="",
        weight=0.0,
        checksum="",
        status=DeadLetterPreferenceStatus.PROPOSED,
    )


class DeadLetterPreferenceRule(Protocol):
    """A rule a dead letter preference must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterPreference) -> list[str]: ...


@dataclass
class DeadLetterPreferenceScoreRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterPreference) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterPreferenceChecksumLengthRule:
    max_length: int

    def check(self, item: DeadLetterPreference) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterPreferenceSegmentLengthRule:
    max_length: int

    def check(self, item: DeadLetterPreference) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterPreferenceRequiredLabelRule:
    message: str

    def check(self, item: DeadLetterPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterPreferenceValidator:
    """Runs every rule of a dead letter preference."""

    rules: list[DeadLetterPreferenceRule]

    def validate(self, item: DeadLetterPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_preference_validator() -> DeadLetterPreferenceValidator:
    return DeadLetterPreferenceValidator(
        rules=[DeadLetterPreferenceScoreRangeRule(min=9.8, max=3729.2), DeadLetterPreferenceChecksumLengthRule(max_length=80), DeadLetterPreferenceSegmentLengthRule(max_length=86400), DeadLetterPreferenceRequiredLabelRule(message="dead letter preference needs a value"), DeadLetterPreferenceCodeLengthRule(max_length=80), DeadLetterPreferenceCodePrefixRule(prefix="REF")],
    )


class DeadLetterPreferenceFactor(Protocol):
    """One step of the dead letter preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterPreference, value: float) -> float: ...


@dataclass
class TieredDeadLetterPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeadLetterPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDeadLetterPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentDeadLetterPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: DeadLetterPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDeadLetterPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeadLetterPreferenceEngine:
    """Runs the dead letter preference steps in order and keeps a trace of each."""

    steps: list[DeadLetterPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeadLetterPreference) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[DeadLetterPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dead_letter_preference_engine() -> DeadLetterPreferenceEngine:
    return DeadLetterPreferenceEngine(
        steps=[TieredDeadLetterPreferenceAdjuster(bounds=[7031.0, 7180.0, 8846.0], rates=[0.94, 0.86, 1.2]), CapDeadLetterPreferenceAdjuster(cap=35353.0), MinimumDeadLetterPreferenceAdjuster(minimum=17.7), SegmentDeadLetterPreferenceAdjuster(factors={"retail": 0.71, "south": 1.19, "west": 0.86}), RoundingDeadLetterPreferenceAdjuster(step=1.0)],
        trace=[],
        floor=2.7,
        ceiling=52229.1,
    )


@dataclass
class DeadLetterPreferenceView:
    """How screens and exports show a dead letter preference."""

    code: str
    label: str
    bytes_scanned_text: str
    score_text: str
    segment: str
    weight: str
    checksum: str
    status_label: str


def to_dead_letter_preference_view(item: DeadLetterPreference) -> DeadLetterPreferenceView:
    return DeadLetterPreferenceView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 80),
        bytes_scanned_text=str(item.bytes_scanned),
        score_text=format(item.score, ".2f"),
        segment=item.segment,
        weight=format(item.weight, ".2f"),
        checksum=truncate(item.checksum, 40),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_preference_views(items: list[DeadLetterPreference]) -> list[DeadLetterPreferenceView]:
    views: list[DeadLetterPreferenceView] = []
    for item in items:
        views.append(to_dead_letter_preference_view(item))
    return views


def sum_dead_letter_preference_view(view: DeadLetterPreferenceView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_score = float(view.score_text)
    parsed_weight = float(view.weight)
    return float(parsed_bytes_scanned) + parsed_score + parsed_weight


@dataclass
class DeadLetterPreferenceReport:
    """Totals of dead letter preferences by segment."""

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


def build_dead_letter_preference_report(
    title: str,
    items: list[DeadLetterPreference],
    clock: Clock,
) -> DeadLetterPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return DeadLetterPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dead_letter_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def dead_letter_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_dead_letter_preference_code(code: str) -> str:
    """Puts a dead letter preference code in its canonical DLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLP-"):
        return clean
    return f"DLP-{clean.replace(' ', '-')}"


def merge_dead_letter_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_dead_letter_baselines_for_preference(items: list[DeadLetterBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_dead_letter_preferences_from_baseline(items: list[DeadLetterBaseline]) -> list[DeadLetterPreference]:
    out: list[DeadLetterPreference] = []
    for item in items:
        derived = new_dead_letter_preference(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_dead_letter_preference(item: DeadLetterPreference) -> str:
    return normalize_dead_letter_reservation_code(item.code)
