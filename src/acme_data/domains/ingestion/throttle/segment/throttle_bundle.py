"""Throttle bundles: the record, its validation rules, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.adjustment.batched_throttle_variance import BatchedThrottleVariance
from acme_data.domains.ingestion.throttle.adjustment.throttle_adjustment import normalize_throttle_adjustment_code
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleBundleStatus(StrEnum):
    """Where a throttle bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ThrottleBundle:
    """A throttle bundle as the throttle team keeps it."""

    code: str
    label: str
    attributes: dict[str, str]
    created_at: int
    feature_name: str
    currency: str
    drift: float
    channel: str
    watermark: int
    status: ThrottleBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ThrottleBundleStatus) -> bool:
        match self.status:
            case ThrottleBundleStatus.NEW:
                match next_:
                    case ThrottleBundleStatus.RUNNING:
                        return True
                return False
            case ThrottleBundleStatus.QUEUED:
                match next_:
                    case ThrottleBundleStatus.FAILED:
                        return True
                return False
            case ThrottleBundleStatus.RUNNING:
                return next_ == ThrottleBundleStatus.DONE or next_ == ThrottleBundleStatus.FAILED
            case ThrottleBundleStatus.DONE:
                return next_ == ThrottleBundleStatus.FAILED
        return False

    def move_to(self, next_: ThrottleBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(self.drift - float(self.created_at), 2)

    def copy(self) -> ThrottleBundle:
        return ThrottleBundle(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            created_at=self.created_at,
            feature_name=self.feature_name,
            currency=self.currency,
            drift=self.drift,
            channel=self.channel,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_throttle_bundle(code: str, label: str) -> ThrottleBundle:
    """Starts a throttle bundle in status new."""
    return ThrottleBundle(
        code=code,
        label=label,
        attributes={},
        created_at=0,
        feature_name="",
        currency="",
        drift=0.0,
        channel="",
        watermark=0,
        status=ThrottleBundleStatus.NEW,
    )


class ThrottleBundleRule(Protocol):
    """A rule a throttle bundle must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleBundle) -> list[str]: ...


@dataclass
class ThrottleBundleCurrencyLengthRule:
    max_length: int

    def check(self, item: ThrottleBundle) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleBundleRequiredCodeRule:
    message: str

    def check(self, item: ThrottleBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleBundleRequiredCurrencyRule:
    message: str

    def check(self, item: ThrottleBundle) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleBundleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleBundle) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleBundleCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleBundleCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleBundleValidator:
    """Runs every rule of a throttle bundle."""

    rules: list[ThrottleBundleRule]

    def validate(self, item: ThrottleBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_bundle_validator() -> ThrottleBundleValidator:
    return ThrottleBundleValidator(
        rules=[ThrottleBundleCurrencyLengthRule(max_length=64), ThrottleBundleRequiredCodeRule(message="throttle bundle needs an entry"), ThrottleBundleRequiredCurrencyRule(message="throttle bundle needs a value"), ThrottleBundleWatermarkRangeRule(min=1000, max=86400), ThrottleBundleCodeLengthRule(max_length=120), ThrottleBundleCodePrefixRule(prefix="OPS")],
    )


class ThrottleBundleStep(Protocol):
    """One step of the throttle bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleBundle, value: float) -> float: ...


@dataclass
class MinimumThrottleBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapThrottleBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredThrottleBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedThrottleBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ThrottleBundleEngine:
    """Runs the throttle bundle steps in order and keeps a trace of each."""

    steps: list[ThrottleBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ThrottleBundle) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_throttle_bundle_engine(flags: Registry) -> ThrottleBundleEngine:
    return ThrottleBundleEngine(
        steps=[MinimumThrottleBundleAdjuster(minimum=36.4), CapThrottleBundleAdjuster(cap=25500.0), TieredThrottleBundleAdjuster(bounds=[644.0, 5375.0, 5549.0], rates=[1.14, 1.04, 0.93]), FlaggedThrottleBundleAdjuster(flags=flags, flag="throttle-bundle-manual", percent=9.1)],
        trace=[],
        floor=0.1,
        ceiling=28982.6,
    )


def throttle_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98575.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98575.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_throttle_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_throttle_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_batched_throttle_variances_for_bundle(items: list[BatchedThrottleVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_throttle_bundles_from_variance(items: list[BatchedThrottleVariance]) -> list[ThrottleBundle]:
    out: list[ThrottleBundle] = []
    for item in items:
        derived = new_throttle_bundle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_throttle_bundle(item: ThrottleBundle) -> str:
    return normalize_throttle_adjustment_code(item.code)
