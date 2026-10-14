"""Tiered topic claims: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.review.topic_review import TopicReview, normalize_topic_review_code
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredTopicClaimStatus(StrEnum):
    """Where a tiered topic claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredTopicClaim:
    """A tiered topic claim. Its code is unique within a tenant."""

    code: str
    label: str
    limit: int
    schema_version: int
    dataset_id: str
    currency: str
    drift: float
    timezone: str
    external_ref: str
    minimum: float
    status: TieredTopicClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredTopicClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredTopicClaimStatus) -> bool:
        match self.status:
            case TieredTopicClaimStatus.PLANNED:
                match next_:
                    case TieredTopicClaimStatus.SCHEDULED | TieredTopicClaimStatus.COMPLETED:
                        return True
                return False
            case TieredTopicClaimStatus.SCHEDULED:
                match next_:
                    case TieredTopicClaimStatus.IN_PROGRESS | TieredTopicClaimStatus.COMPLETED:
                        return True
                return False
            case TieredTopicClaimStatus.IN_PROGRESS:
                return next_ == TieredTopicClaimStatus.COMPLETED or next_ == TieredTopicClaimStatus.CANCELLED
            case TieredTopicClaimStatus.COMPLETED:
                return next_ == TieredTopicClaimStatus.CANCELLED
        return False

    def move_to(self, next_: TieredTopicClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered topic claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(self.minimum + self.drift, 2)

    def copy(self) -> TieredTopicClaim:
        return TieredTopicClaim(
            code=self.code,
            label=self.label,
            limit=self.limit,
            schema_version=self.schema_version,
            dataset_id=self.dataset_id,
            currency=self.currency,
            drift=self.drift,
            timezone=self.timezone,
            external_ref=self.external_ref,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_topic_claim(code: str, label: str) -> TieredTopicClaim:
    """Starts a tiered topic claim in status planned."""
    return TieredTopicClaim(
        code=code,
        label=label,
        limit=0,
        schema_version=0,
        dataset_id="",
        currency="",
        drift=0.0,
        timezone="",
        external_ref="",
        minimum=0.0,
        status=TieredTopicClaimStatus.PLANNED,
    )


class TieredTopicClaimRule(Protocol):
    """A rule a tiered topic claim must pass. Check returns its problems, or none."""

    def check(self, item: TieredTopicClaim) -> list[str]: ...


@dataclass
class TieredTopicClaimLimitRangeRule:
    min: int
    max: int

    def check(self, item: TieredTopicClaim) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredTopicClaimRequiredCodeRule:
    message: str

    def check(self, item: TieredTopicClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredTopicClaimLabelLengthRule:
    max_length: int

    def check(self, item: TieredTopicClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTopicClaimMinimumRangeRule:
    min: float
    max: float

    def check(self, item: TieredTopicClaim) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredTopicClaimCurrencyLengthRule:
    max_length: int

    def check(self, item: TieredTopicClaim) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTopicClaimDatasetIdLengthRule:
    max_length: int

    def check(self, item: TieredTopicClaim) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTopicClaimValidator:
    """Runs every rule of a tiered topic claim."""

    rules: list[TieredTopicClaimRule]

    def validate(self, item: TieredTopicClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredTopicClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredTopicClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_topic_claim_validator() -> TieredTopicClaimValidator:
    return TieredTopicClaimValidator(
        rules=[TieredTopicClaimLimitRangeRule(min=16, max=255), TieredTopicClaimRequiredCodeRule(message="tiered topic claim needs an entry"), TieredTopicClaimLabelLengthRule(max_length=120), TieredTopicClaimMinimumRangeRule(min=1.9, max=3512.6), TieredTopicClaimCurrencyLengthRule(max_length=32), TieredTopicClaimDatasetIdLengthRule(max_length=3600)],
    )


class TieredTopicClaimModifier(Protocol):
    """One step of the tiered topic claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredTopicClaim, value: float) -> float: ...


@dataclass
class LabelTieredTopicClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredTopicClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTieredTopicClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredTopicClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredTopicClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredTopicClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTieredTopicClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredTopicClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredTopicClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredTopicClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredTopicClaimMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: TieredTopicClaim, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredTopicClaimEngine:
    """Runs the tiered topic claim steps in order and keeps a trace of each."""

    steps: list[TieredTopicClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredTopicClaim) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredTopicClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_topic_claim_engine(flags: Registry) -> TieredTopicClaimEngine:
    return TieredTopicClaimEngine(
        steps=[LabelTieredTopicClaimAdjuster(factors={"central": 1.26, "south": 1.29, "online": 1.34}), PercentTieredTopicClaimAdjuster(percent=0.5), MinimumTieredTopicClaimAdjuster(minimum=34.8), FlaggedTieredTopicClaimAdjuster(flags=flags, flag="tiered-topic-claim-legacy", percent=-8.6), TieredTieredTopicClaimAdjuster(bounds=[7068.0, 8770.0], rates=[0.98, 1.19]), TieredTopicClaimMinimumOffsetAdjuster(weight=1.45)],
        trace=[],
        floor=1.2,
        ceiling=8055.7,
    )


def normalize_tiered_topic_claim_code(code: str) -> str:
    """Puts a tiered topic claim code in its canonical TTC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TTC-"):
        return clean
    return f"TTC-{clean.replace(' ', '-')}"


def probe_tiered_topic_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-topic-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_tiered_topic_claim(score: float) -> str:
    """Names the band a tiered topic claim score falls in."""
    if score < 42.4:
        return "low"
    if score < 49.0:
        return "medium"
    if score < 51.2:
        return "high"
    if score < 60.5:
        return "watch"
    return "ok"


def tiered_topic_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_topic_reviews_for_claim(items: list[TopicReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_tiered_topic_claims_from_review(items: list[TopicReview]) -> list[TieredTopicClaim]:
    out: list[TieredTopicClaim] = []
    for item in items:
        derived = new_tiered_topic_claim(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_tiered_topic_claim(item: TieredTopicClaim) -> str:
    return normalize_topic_review_code(item.code)
