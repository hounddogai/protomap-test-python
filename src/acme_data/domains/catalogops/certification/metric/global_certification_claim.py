"""Global certification claims: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalCertificationClaimStatus(StrEnum):
    """Where a global certification claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalCertificationClaim:
    """One global certification claim, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    duration_minutes: int
    job_id: str
    unit: str
    attributes: dict[str, str]
    freshness_hours: int
    watermark: int
    score: float
    ceiling: float
    status: GlobalCertificationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCertificationClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalCertificationClaimStatus) -> bool:
        match self.status:
            case GlobalCertificationClaimStatus.REQUESTED:
                match next_:
                    case GlobalCertificationClaimStatus.GRANTED:
                        return True
                return False
            case GlobalCertificationClaimStatus.GRANTED:
                match next_:
                    case GlobalCertificationClaimStatus.REVOKED:
                        return True
                return False
            case GlobalCertificationClaimStatus.REVOKED:
                match next_:
                    case GlobalCertificationClaimStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalCertificationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global certification claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global certification claim'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.ceiling - float(self.duration_minutes), 2)

    def copy(self) -> GlobalCertificationClaim:
        return GlobalCertificationClaim(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            duration_minutes=self.duration_minutes,
            job_id=self.job_id,
            unit=self.unit,
            attributes=self.attributes,
            freshness_hours=self.freshness_hours,
            watermark=self.watermark,
            score=self.score,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_certification_claim(code: str, label: str) -> GlobalCertificationClaim:
    """Starts a global certification claim in status requested."""
    return GlobalCertificationClaim(
        code=code,
        label=label,
        reviewer="",
        duration_minutes=0,
        job_id="",
        unit="",
        attributes={},
        freshness_hours=0,
        watermark=0,
        score=0.0,
        ceiling=0.0,
        status=GlobalCertificationClaimStatus.REQUESTED,
    )


class GlobalCertificationClaimRule(Protocol):
    """A rule a global certification claim must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCertificationClaim) -> list[str]: ...


@dataclass
class GlobalCertificationClaimScoreRangeRule:
    min: float
    max: float

    def check(self, item: GlobalCertificationClaim) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class GlobalCertificationClaimRequiredJobIdRule:
    message: str

    def check(self, item: GlobalCertificationClaim) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCertificationClaimCodeLengthRule:
    max_length: int

    def check(self, item: GlobalCertificationClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCertificationClaimReviewerLengthRule:
    max_length: int

    def check(self, item: GlobalCertificationClaim) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCertificationClaimRequiredLabelRule:
    message: str

    def check(self, item: GlobalCertificationClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCertificationClaimFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCertificationClaim) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCertificationClaimValidator:
    """Runs every rule of a global certification claim."""

    rules: list[GlobalCertificationClaimRule]

    def validate(self, item: GlobalCertificationClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalCertificationClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCertificationClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_certification_claim_validator() -> GlobalCertificationClaimValidator:
    return GlobalCertificationClaimValidator(
        rules=[GlobalCertificationClaimScoreRangeRule(min=7.4, max=1184.9), GlobalCertificationClaimRequiredJobIdRule(message="global certification claim needs this field"), GlobalCertificationClaimCodeLengthRule(max_length=255), GlobalCertificationClaimReviewerLengthRule(max_length=16), GlobalCertificationClaimRequiredLabelRule(message="global certification claim needs this field"), GlobalCertificationClaimFreshnessHoursRangeRule(min=255, max=1000)],
    )


class GlobalCertificationClaimAdjuster(Protocol):
    """One step of the global certification claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCertificationClaim, value: float) -> float: ...


@dataclass
class UnitGlobalCertificationClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: GlobalCertificationClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGlobalCertificationClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCertificationClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlobalCertificationClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalCertificationClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalCertificationClaimEngine:
    """Runs the global certification claim steps in order and keeps a trace of each."""

    steps: list[GlobalCertificationClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalCertificationClaim) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[GlobalCertificationClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_certification_claim_engine() -> GlobalCertificationClaimEngine:
    return GlobalCertificationClaimEngine(
        steps=[UnitGlobalCertificationClaimAdjuster(factors={"west": 1.03, "south": 0.85}), RoundingGlobalCertificationClaimAdjuster(step=1.0), PercentGlobalCertificationClaimAdjuster(percent=11.9)],
        trace=[],
        floor=2.3,
        ceiling=84952.1,
    )


@dataclass
class GlobalCertificationClaimReport:
    """Totals of global certification claims by unit."""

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


def build_global_certification_claim_report(
    title: str,
    items: list[GlobalCertificationClaim],
    clock: Clock,
) -> GlobalCertificationClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalCertificationClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_global_certification_claim(score: float) -> str:
    """Names the band a global certification claim score falls in."""
    if score < 60.6:
        return "medium"
    if score < 88.7:
        return "critical"
    return "watch"


def merge_global_certification_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_certification_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61413.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61413.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_global_certification_claim_code(code: str) -> str:
    """Puts a global certification claim code in its canonical GCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCC-"):
        return clean
    return f"GCC-{clean.replace(' ', '-')}"
