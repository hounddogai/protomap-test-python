"""Legacy mapping claims: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyMappingClaimStatus(StrEnum):
    """Where a legacy mapping claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyMappingClaim:
    """One legacy mapping claim, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    floor_value: float
    column: str
    summary: str
    revision: int
    priority: int
    ends_at: int
    feature_name: str
    active: bool
    status: LegacyMappingClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMappingClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyMappingClaimStatus) -> bool:
        match self.status:
            case LegacyMappingClaimStatus.PLANNED:
                match next_:
                    case LegacyMappingClaimStatus.IN_PROGRESS | LegacyMappingClaimStatus.COMPLETED:
                        return True
                return False
            case LegacyMappingClaimStatus.SCHEDULED:
                match next_:
                    case LegacyMappingClaimStatus.IN_PROGRESS:
                        return True
                return False
            case LegacyMappingClaimStatus.IN_PROGRESS:
                match next_:
                    case LegacyMappingClaimStatus.COMPLETED | LegacyMappingClaimStatus.CANCELLED:
                        return True
                return False
            case LegacyMappingClaimStatus.COMPLETED:
                return next_ == LegacyMappingClaimStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyMappingClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy mapping claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.ends_at) * float(self.priority), 2)

    def copy(self) -> LegacyMappingClaim:
        return LegacyMappingClaim(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            floor_value=self.floor_value,
            column=self.column,
            summary=self.summary,
            revision=self.revision,
            priority=self.priority,
            ends_at=self.ends_at,
            feature_name=self.feature_name,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_mapping_claim(code: str, name: str) -> LegacyMappingClaim:
    """Starts a legacy mapping claim in status planned."""
    return LegacyMappingClaim(
        code=code,
        name=name,
        freshness_hours=0,
        floor_value=0.0,
        column="",
        summary="",
        revision=0,
        priority=0,
        ends_at=0,
        feature_name="",
        active=False,
        status=LegacyMappingClaimStatus.PLANNED,
    )


class LegacyMappingClaimRule(Protocol):
    """A rule a legacy mapping claim must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMappingClaim) -> list[str]: ...


@dataclass
class LegacyMappingClaimCodeLengthRule:
    max_length: int

    def check(self, item: LegacyMappingClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMappingClaimPriorityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyMappingClaim) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class LegacyMappingClaimRequiredColumnRule:
    message: str

    def check(self, item: LegacyMappingClaim) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMappingClaimNameLengthRule:
    max_length: int

    def check(self, item: LegacyMappingClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMappingClaimColumnLengthRule:
    max_length: int

    def check(self, item: LegacyMappingClaim) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMappingClaimValidator:
    """Runs every rule of a legacy mapping claim."""

    rules: list[LegacyMappingClaimRule]

    def validate(self, item: LegacyMappingClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyMappingClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMappingClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_mapping_claim_validator() -> LegacyMappingClaimValidator:
    return LegacyMappingClaimValidator(
        rules=[LegacyMappingClaimCodeLengthRule(max_length=80), LegacyMappingClaimPriorityRangeRule(min=16, max=64), LegacyMappingClaimRequiredColumnRule(message="legacy mapping claim needs this field"), LegacyMappingClaimNameLengthRule(max_length=16), LegacyMappingClaimColumnLengthRule(max_length=86400)],
    )


class LegacyMappingClaimAdjuster(Protocol):
    """One step of the legacy mapping claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyMappingClaim, value: float) -> float: ...


@dataclass
class PercentLegacyMappingClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyMappingClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyMappingClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyMappingClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLegacyMappingClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyMappingClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyMappingClaimEngine:
    """Runs the legacy mapping claim steps in order and keeps a trace of each."""

    steps: list[LegacyMappingClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyMappingClaim) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[LegacyMappingClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_mapping_claim_engine() -> LegacyMappingClaimEngine:
    return LegacyMappingClaimEngine(
        steps=[PercentLegacyMappingClaimAdjuster(percent=11.4), TieredLegacyMappingClaimAdjuster(bounds=[515.0, 2234.0, 3092.0], rates=[0.96, 0.92, 0.94]), RoundingLegacyMappingClaimAdjuster(step=0.5)],
        trace=[],
        floor=0.3,
        ceiling=76838.6,
    )


@dataclass
class LegacyMappingClaimView:
    """How screens and exports show a legacy mapping claim."""

    code: str
    name: str
    freshness_hours: str
    floor_value_text: str
    column: str
    summary_text: str
    revision: str
    priority: str
    ends_at: str
    feature_name_text: str
    active: str
    status_label: str


def to_legacy_mapping_claim_view(item: LegacyMappingClaim) -> LegacyMappingClaimView:
    return LegacyMappingClaimView(
        code=item.code,
        name=truncate(item.name, 80),
        freshness_hours=str(item.freshness_hours),
        floor_value_text=format(item.floor_value, ".2f"),
        column=truncate(item.column, 40),
        summary_text=truncate(item.summary, 64),
        revision=str(item.revision),
        priority=str(item.priority),
        ends_at=str(item.ends_at),
        feature_name_text=truncate(item.feature_name, 40),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_legacy_mapping_claim_views(items: list[LegacyMappingClaim]) -> list[LegacyMappingClaimView]:
    views: list[LegacyMappingClaimView] = []
    for item in items:
        views.append(to_legacy_mapping_claim_view(item))
    return views


def sum_legacy_mapping_claim_view(view: LegacyMappingClaimView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_floor_value = float(view.floor_value_text)
    parsed_revision = int(view.revision)
    return float(parsed_freshness_hours) + parsed_floor_value + float(parsed_revision)


def normalize_legacy_mapping_claim_code(code: str) -> str:
    """Puts a legacy mapping claim code in its canonical LMC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMC-"):
        return clean
    return f"LMC-{clean.replace(' ', '-')}"


def probe_legacy_mapping_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-mapping-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_mapping_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27734.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27734.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_mapping_claim(score: float) -> str:
    """Names the band a legacy mapping claim score falls in."""
    if score < 5.0:
        return "medium"
    if score < 22.5:
        return "high"
    if score < 87.7:
        return "watch"
    return "ok"
