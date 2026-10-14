"""Legacy partition plan notices: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyPartitionPlanNoticeStatus(StrEnum):
    """Where a legacy partition plan notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyPartitionPlanNotice:
    """A legacy partition plan notice as the partition plan team keeps it."""

    code: str
    title: str
    maximum: float
    reviewer: str
    drift: float
    active: bool
    grace_days: int
    cost: float
    minimum: float
    approved: bool
    status: LegacyPartitionPlanNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyPartitionPlanNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyPartitionPlanNoticeStatus) -> bool:
        match self.status:
            case LegacyPartitionPlanNoticeStatus.CREATED:
                return next_ == LegacyPartitionPlanNoticeStatus.VALIDATED or next_ == LegacyPartitionPlanNoticeStatus.PUBLISHED
            case LegacyPartitionPlanNoticeStatus.VALIDATED:
                match next_:
                    case LegacyPartitionPlanNoticeStatus.RETIRED:
                        return True
                return False
            case LegacyPartitionPlanNoticeStatus.PUBLISHED:
                match next_:
                    case LegacyPartitionPlanNoticeStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyPartitionPlanNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy partition plan notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_load(self) -> float:
        return round(self.maximum - self.minimum, 2)

    def copy(self) -> LegacyPartitionPlanNotice:
        return LegacyPartitionPlanNotice(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            reviewer=self.reviewer,
            drift=self.drift,
            active=self.active,
            grace_days=self.grace_days,
            cost=self.cost,
            minimum=self.minimum,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_partition_plan_notice(code: str, title: str) -> LegacyPartitionPlanNotice:
    """Starts a legacy partition plan notice in status created."""
    return LegacyPartitionPlanNotice(
        code=code,
        title=title,
        maximum=0.0,
        reviewer="",
        drift=0.0,
        active=False,
        grace_days=0,
        cost=0.0,
        minimum=0.0,
        approved=False,
        status=LegacyPartitionPlanNoticeStatus.CREATED,
    )


class LegacyPartitionPlanNoticeRule(Protocol):
    """A rule a legacy partition plan notice must pass. Check returns its problems, or none."""

    def check(self, item: LegacyPartitionPlanNotice) -> list[str]: ...


@dataclass
class LegacyPartitionPlanNoticeRequiredTitleRule:
    message: str

    def check(self, item: LegacyPartitionPlanNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyPartitionPlanNoticeCostRangeRule:
    min: float
    max: float

    def check(self, item: LegacyPartitionPlanNotice) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class LegacyPartitionPlanNoticeDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyPartitionPlanNotice) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyPartitionPlanNoticeRequiredCodeRule:
    message: str

    def check(self, item: LegacyPartitionPlanNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyPartitionPlanNoticeReviewerLengthRule:
    max_length: int

    def check(self, item: LegacyPartitionPlanNotice) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPartitionPlanNoticeRequiredReviewerRule:
    message: str

    def check(self, item: LegacyPartitionPlanNotice) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyPartitionPlanNoticeValidator:
    """Runs every rule of a legacy partition plan notice."""

    rules: list[LegacyPartitionPlanNoticeRule]

    def validate(self, item: LegacyPartitionPlanNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyPartitionPlanNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyPartitionPlanNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_partition_plan_notice_validator() -> LegacyPartitionPlanNoticeValidator:
    return LegacyPartitionPlanNoticeValidator(
        rules=[LegacyPartitionPlanNoticeRequiredTitleRule(message="legacy partition plan notice needs this field"), LegacyPartitionPlanNoticeCostRangeRule(min=1.8, max=637.9), LegacyPartitionPlanNoticeDriftRangeRule(min=9.5, max=1889.5), LegacyPartitionPlanNoticeRequiredCodeRule(message="legacy partition plan notice needs a value"), LegacyPartitionPlanNoticeReviewerLengthRule(max_length=64), LegacyPartitionPlanNoticeRequiredReviewerRule(message="legacy partition plan notice needs this field")],
    )


class LegacyPartitionPlanNoticeModifier(Protocol):
    """One step of the legacy partition plan notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyPartitionPlanNotice, value: float) -> float: ...


@dataclass
class PercentLegacyPartitionPlanNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyPartitionPlanNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyPartitionPlanNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyPartitionPlanNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyPartitionPlanNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyPartitionPlanNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyPartitionPlanNoticeGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: LegacyPartitionPlanNotice, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class TitleLegacyPartitionPlanNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyPartitionPlanNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyPartitionPlanNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyPartitionPlanNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyPartitionPlanNoticeEngine:
    """Runs the legacy partition plan notice steps in order and keeps a trace of each."""

    steps: list[LegacyPartitionPlanNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyPartitionPlanNotice) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[LegacyPartitionPlanNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_partition_plan_notice_engine(flags: Registry) -> LegacyPartitionPlanNoticeEngine:
    return LegacyPartitionPlanNoticeEngine(
        steps=[PercentLegacyPartitionPlanNoticeAdjuster(percent=-14.3), TieredLegacyPartitionPlanNoticeAdjuster(bounds=[1419.0, 2101.0, 9750.0], rates=[1.06, 0.84, 0.89]), FlaggedLegacyPartitionPlanNoticeAdjuster(flags=flags, flag="legacy-partition-plan-notice-adaptive", percent=-4.1), LegacyPartitionPlanNoticeGraceDaysOffsetAdjuster(weight=0.74), TitleLegacyPartitionPlanNoticeAdjuster(factors={"online": 0.87}), RoundingLegacyPartitionPlanNoticeAdjuster(step=5.0)],
        trace=[],
        floor=4.6,
        ceiling=29519.9,
    )


def legacy_partition_plan_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88080.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88080.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_partition_plan_notice_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def legacy_partition_plan_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_legacy_partition_plan_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-partition-plan-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
