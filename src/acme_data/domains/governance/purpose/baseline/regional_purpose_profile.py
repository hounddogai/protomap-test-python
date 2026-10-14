"""Regional purpose profiles: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalPurposeProfileStatus(StrEnum):
    """Where a regional purpose profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalPurposeProfile:
    """A regional purpose profile. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    checksum: str
    drift: float
    threshold: float
    cost: float
    external_ref: str
    watermark: int
    status: RegionalPurposeProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalPurposeProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalPurposeProfileStatus) -> bool:
        match self.status:
            case RegionalPurposeProfileStatus.CREATED:
                match next_:
                    case RegionalPurposeProfileStatus.PUBLISHED:
                        return True
                return False
            case RegionalPurposeProfileStatus.VALIDATED:
                match next_:
                    case RegionalPurposeProfileStatus.PUBLISHED | RegionalPurposeProfileStatus.RETIRED:
                        return True
                return False
            case RegionalPurposeProfileStatus.PUBLISHED:
                match next_:
                    case RegionalPurposeProfileStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalPurposeProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional purpose profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_total(self) -> float:
        return round(self.amount - float(self.watermark), 2)

    def copy(self) -> RegionalPurposeProfile:
        return RegionalPurposeProfile(
            code=self.code,
            name=self.name,
            amount=self.amount,
            checksum=self.checksum,
            drift=self.drift,
            threshold=self.threshold,
            cost=self.cost,
            external_ref=self.external_ref,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_purpose_profile(code: str, name: str) -> RegionalPurposeProfile:
    """Starts a regional purpose profile in status created."""
    return RegionalPurposeProfile(
        code=code,
        name=name,
        amount=0.0,
        checksum="",
        drift=0.0,
        threshold=0.0,
        cost=0.0,
        external_ref="",
        watermark=0,
        status=RegionalPurposeProfileStatus.CREATED,
    )


class RegionalPurposeProfileRule(Protocol):
    """A rule a regional purpose profile must pass. Check returns its problems, or none."""

    def check(self, item: RegionalPurposeProfile) -> list[str]: ...


@dataclass
class RegionalPurposeProfileNameLengthRule:
    max_length: int

    def check(self, item: RegionalPurposeProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalPurposeProfileThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RegionalPurposeProfile) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class RegionalPurposeProfileAmountRangeRule:
    min: float
    max: float

    def check(self, item: RegionalPurposeProfile) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class RegionalPurposeProfileValidator:
    """Runs every rule of a regional purpose profile."""

    rules: list[RegionalPurposeProfileRule]

    def validate(self, item: RegionalPurposeProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalPurposeProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalPurposeProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_purpose_profile_validator() -> RegionalPurposeProfileValidator:
    return RegionalPurposeProfileValidator(
        rules=[RegionalPurposeProfileNameLengthRule(max_length=3600), RegionalPurposeProfileThresholdRangeRule(min=4.4, max=2801.3), RegionalPurposeProfileAmountRangeRule(min=10.0, max=3200.7)],
    )


class RegionalPurposeProfileAdjuster(Protocol):
    """One step of the regional purpose profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalPurposeProfile, value: float) -> float: ...


@dataclass
class CapRegionalPurposeProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalPurposeProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRegionalPurposeProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalPurposeProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalPurposeProfileThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: RegionalPurposeProfile, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class TieredRegionalPurposeProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalPurposeProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRegionalPurposeProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalPurposeProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalPurposeProfileEngine:
    """Runs the regional purpose profile steps in order and keeps a trace of each."""

    steps: list[RegionalPurposeProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalPurposeProfile) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[RegionalPurposeProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_purpose_profile_engine() -> RegionalPurposeProfileEngine:
    return RegionalPurposeProfileEngine(
        steps=[CapRegionalPurposeProfileAdjuster(cap=3064.0), PercentRegionalPurposeProfileAdjuster(percent=-8.1), RegionalPurposeProfileThresholdOffsetAdjuster(weight=0.19), TieredRegionalPurposeProfileAdjuster(bounds=[3071.0, 3781.0, 6295.0, 7180.0], rates=[1.06, 1.02, 1.13, 1.05]), MinimumRegionalPurposeProfileAdjuster(minimum=44.3)],
        trace=[],
        floor=0.9,
        ceiling=56837.6,
    )


@dataclass
class RegionalPurposeProfileReport:
    """Totals of regional purpose profiles by name."""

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


def build_regional_purpose_profile_report(
    title: str,
    items: list[RegionalPurposeProfile],
    clock: Clock,
) -> RegionalPurposeProfileReport:
    groups: dict[str, list[RegionalPurposeProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalPurposeProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return RegionalPurposeProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_purpose_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1986.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1986.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_purpose_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-purpose-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_regional_purpose_profile(score: float) -> str:
    """Names the band a regional purpose profile score falls in."""
    if score < 6.6:
        return "minimal"
    if score < 22.4:
        return "high"
    return "low"


def normalize_regional_purpose_profile_code(code: str) -> str:
    """Puts a regional purpose profile code in its canonical RPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPP-"):
        return clean
    return f"RPP-{clean.replace(' ', '-')}"
