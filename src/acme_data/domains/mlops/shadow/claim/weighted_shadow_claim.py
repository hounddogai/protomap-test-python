"""Weighted shadow claims: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class WeightedShadowClaimStatus(StrEnum):
    """Where a weighted shadow claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedShadowClaim:
    """A weighted shadow claim. Its code is unique within a tenant."""

    code: str
    title: str
    ratio: float
    region: str
    timezone: str
    model_id: str
    approved: bool
    contact_email: str
    discount: float
    status: WeightedShadowClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedShadowClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedShadowClaimStatus) -> bool:
        match self.status:
            case WeightedShadowClaimStatus.NEW:
                return next_ == WeightedShadowClaimStatus.RUNNING
            case WeightedShadowClaimStatus.QUEUED:
                return next_ == WeightedShadowClaimStatus.DONE or next_ == WeightedShadowClaimStatus.FAILED
            case WeightedShadowClaimStatus.RUNNING:
                return next_ == WeightedShadowClaimStatus.DONE
            case WeightedShadowClaimStatus.DONE:
                match next_:
                    case WeightedShadowClaimStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedShadowClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted shadow claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted shadow claim'} {self.code}"

    def net_value(self) -> float:
        return round(self.discount * self.ratio, 2)

    def copy(self) -> WeightedShadowClaim:
        return WeightedShadowClaim(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            region=self.region,
            timezone=self.timezone,
            model_id=self.model_id,
            approved=self.approved,
            contact_email=self.contact_email,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_shadow_claim(code: str, title: str) -> WeightedShadowClaim:
    """Starts a weighted shadow claim in status new."""
    return WeightedShadowClaim(
        code=code,
        title=title,
        ratio=0.0,
        region="",
        timezone="",
        model_id="",
        approved=False,
        contact_email="",
        discount=0.0,
        status=WeightedShadowClaimStatus.NEW,
    )


class WeightedShadowClaimRule(Protocol):
    """A rule a weighted shadow claim must pass. Check returns its problems, or none."""

    def check(self, item: WeightedShadowClaim) -> list[str]: ...


@dataclass
class WeightedShadowClaimCodePrefixRule:
    prefix: str

    def check(self, item: WeightedShadowClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedShadowClaimAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: WeightedShadowClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is inconsistent"]
        return []


@dataclass
class WeightedShadowClaimRequiredTitleRule:
    message: str

    def check(self, item: WeightedShadowClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedShadowClaimRatioRangeRule:
    min: float
    max: float

    def check(self, item: WeightedShadowClaim) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class WeightedShadowClaimValidator:
    """Runs every rule of a weighted shadow claim."""

    rules: list[WeightedShadowClaimRule]

    def validate(self, item: WeightedShadowClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedShadowClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedShadowClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_shadow_claim_validator() -> WeightedShadowClaimValidator:
    return WeightedShadowClaimValidator(
        rules=[WeightedShadowClaimCodePrefixRule(prefix="OPS"), WeightedShadowClaimAllowedTimezoneRule(allowed=[]), WeightedShadowClaimRequiredTitleRule(message="weighted shadow claim needs a value"), WeightedShadowClaimRatioRangeRule(min=7.0, max=2258.4)],
    )


class WeightedShadowClaimModifier(Protocol):
    """One step of the weighted shadow claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedShadowClaim, value: float) -> float: ...


@dataclass
class WeightedShadowClaimRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: WeightedShadowClaim, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class RoundingWeightedShadowClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedShadowClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredWeightedShadowClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedShadowClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumWeightedShadowClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedShadowClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWeightedShadowClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedShadowClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedShadowClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedShadowClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedShadowClaimEngine:
    """Runs the weighted shadow claim steps in order and keeps a trace of each."""

    steps: list[WeightedShadowClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedShadowClaim) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedShadowClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_shadow_claim_engine(flags: Registry) -> WeightedShadowClaimEngine:
    return WeightedShadowClaimEngine(
        steps=[WeightedShadowClaimRatioOffsetAdjuster(weight=1.49), RoundingWeightedShadowClaimAdjuster(step=5.0), TieredWeightedShadowClaimAdjuster(bounds=[3730.0, 8894.0], rates=[0.91, 1.02]), MinimumWeightedShadowClaimAdjuster(minimum=19.0), PercentWeightedShadowClaimAdjuster(percent=14.2), FlaggedWeightedShadowClaimAdjuster(flags=flags, flag="weighted-shadow-claim-batched", percent=-5.3)],
        trace=[],
        floor=3.5,
        ceiling=96014.6,
    )


def merge_weighted_shadow_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_weighted_shadow_claim(score: float) -> str:
    """Names the band a weighted shadow claim score falls in."""
    if score < 8.1:
        return "watch"
    if score < 36.4:
        return "minimal"
    if score < 43.5:
        return "low"
    return "high"


def normalize_weighted_shadow_claim_code(code: str) -> str:
    """Puts a weighted shadow claim code in its canonical WSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WSC-"):
        return clean
    return f"WSC-{clean.replace(' ', '-')}"


def weighted_shadow_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
