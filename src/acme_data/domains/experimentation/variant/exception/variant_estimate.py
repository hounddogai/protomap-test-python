"""Variant estimates: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class VariantEstimateStatus(StrEnum):
    """Where a variant estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class VariantEstimate:
    """One variant estimate, with what the planners need to act on it."""

    code: str
    name: str
    external_ref: str
    currency: str
    null_ratio: float
    pinned: bool
    description: str
    dataset_id: str
    status: VariantEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: VariantEstimateStatus) -> bool:
        match self.status:
            case VariantEstimateStatus.OPEN:
                return next_ == VariantEstimateStatus.IN_REVIEW
            case VariantEstimateStatus.IN_REVIEW:
                match next_:
                    case VariantEstimateStatus.RESOLVED:
                        return True
                return False
            case VariantEstimateStatus.RESOLVED:
                match next_:
                    case VariantEstimateStatus.REOPENED | VariantEstimateStatus.ARCHIVED:
                        return True
                return False
            case VariantEstimateStatus.REOPENED:
                return next_ == VariantEstimateStatus.ARCHIVED
        return False

    def move_to(self, next_: VariantEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> VariantEstimate:
        return VariantEstimate(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            currency=self.currency,
            null_ratio=self.null_ratio,
            pinned=self.pinned,
            description=self.description,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_variant_estimate(code: str, name: str) -> VariantEstimate:
    """Starts a variant estimate in status open."""
    return VariantEstimate(
        code=code,
        name=name,
        external_ref="",
        currency="",
        null_ratio=0.0,
        pinned=False,
        description="",
        dataset_id="",
        status=VariantEstimateStatus.OPEN,
    )


class VariantEstimateRule(Protocol):
    """A rule a variant estimate must pass. Check returns its problems, or none."""

    def check(self, item: VariantEstimate) -> list[str]: ...


@dataclass
class VariantEstimateRequiredExternalRefRule:
    message: str

    def check(self, item: VariantEstimate) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantEstimateRequiredCurrencyRule:
    message: str

    def check(self, item: VariantEstimate) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantEstimatePinnedGuardRule:
    limit: float

    def check(self, item: VariantEstimate) -> list[str]:
        if item.pinned and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while pinned"]
        return []


@dataclass
class VariantEstimateCodeLengthRule:
    max_length: int

    def check(self, item: VariantEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantEstimateValidator:
    """Runs every rule of a variant estimate."""

    rules: list[VariantEstimateRule]

    def validate(self, item: VariantEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_estimate_validator() -> VariantEstimateValidator:
    return VariantEstimateValidator(
        rules=[VariantEstimateRequiredExternalRefRule(message="variant estimate needs this field"), VariantEstimateRequiredCurrencyRule(message="variant estimate needs this field"), VariantEstimatePinnedGuardRule(limit=5.7), VariantEstimateCodeLengthRule(max_length=16)],
    )


class VariantEstimateAdjuster(Protocol):
    """One step of the variant estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantEstimate, value: float) -> float: ...


@dataclass
class CapVariantEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameVariantEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: VariantEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedVariantEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumVariantEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredVariantEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingVariantEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class VariantEstimateEngine:
    """Runs the variant estimate steps in order and keeps a trace of each."""

    steps: list[VariantEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: VariantEstimate) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[VariantEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_variant_estimate_engine(flags: Registry) -> VariantEstimateEngine:
    return VariantEstimateEngine(
        steps=[CapVariantEstimateAdjuster(cap=1259.0), NameVariantEstimateAdjuster(factors={"north": 0.82, "west": 0.98}), FlaggedVariantEstimateAdjuster(flags=flags, flag="variant-estimate-batched", percent=3.5), MinimumVariantEstimateAdjuster(minimum=9.8), TieredVariantEstimateAdjuster(bounds=[745.0, 8688.0, 9560.0], rates=[0.8, 0.95, 0.98]), RoundingVariantEstimateAdjuster(step=0.25)],
        trace=[],
        floor=4.4,
        ceiling=44498.8,
    )


@dataclass
class VariantEstimateView:
    """How screens and exports show a variant estimate."""

    code_text: str
    name: str
    external_ref: str
    currency: str
    null_ratio_text: str
    pinned: str
    description: str
    dataset_id: str
    status_label: str


def to_variant_estimate_view(item: VariantEstimate) -> VariantEstimateView:
    return VariantEstimateView(
        code_text=item.code,
        name=item.name,
        external_ref=item.external_ref,
        currency=item.currency,
        null_ratio_text=format(item.null_ratio, ".2f"),
        pinned=f"{item.pinned}",
        description=item.description,
        dataset_id=truncate(item.dataset_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_variant_estimate_views(items: list[VariantEstimate]) -> list[VariantEstimateView]:
    views: list[VariantEstimateView] = []
    for item in items:
        views.append(to_variant_estimate_view(item))
    return views


def sum_variant_estimate_view(view: VariantEstimateView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_null_ratio


def normalize_variant_estimate_code(code: str) -> str:
    """Puts a variant estimate code in its canonical VE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VE-"):
        return clean
    return f"VE-{clean.replace(' ', '-')}"


def merge_variant_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_variant_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("variant-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
