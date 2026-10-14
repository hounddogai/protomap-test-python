"""Batched variant bundles: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedVariantBundleStatus(StrEnum):
    """Where a batched variant bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedVariantBundle:
    """A batched variant bundle. Its code is unique within a tenant."""

    code: str
    name: str
    feature_name: str
    model_id: str
    phone: str
    retries: int
    discount: float
    threshold: float
    revision: int
    contact_email: str
    status: BatchedVariantBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedVariantBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedVariantBundleStatus) -> bool:
        match self.status:
            case BatchedVariantBundleStatus.REQUESTED:
                match next_:
                    case BatchedVariantBundleStatus.GRANTED:
                        return True
                return False
            case BatchedVariantBundleStatus.GRANTED:
                match next_:
                    case BatchedVariantBundleStatus.REVOKED:
                        return True
                return False
            case BatchedVariantBundleStatus.REVOKED:
                match next_:
                    case BatchedVariantBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedVariantBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched variant bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_volume(self) -> float:
        return round(float(self.revision) - float(self.retries), 2)

    def copy(self) -> BatchedVariantBundle:
        return BatchedVariantBundle(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            model_id=self.model_id,
            phone=self.phone,
            retries=self.retries,
            discount=self.discount,
            threshold=self.threshold,
            revision=self.revision,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_variant_bundle(code: str, name: str) -> BatchedVariantBundle:
    """Starts a batched variant bundle in status requested."""
    return BatchedVariantBundle(
        code=code,
        name=name,
        feature_name="",
        model_id="",
        phone="",
        retries=0,
        discount=0.0,
        threshold=0.0,
        revision=0,
        contact_email="",
        status=BatchedVariantBundleStatus.REQUESTED,
    )


class BatchedVariantBundleRule(Protocol):
    """A rule a batched variant bundle must pass. Check returns its problems, or none."""

    def check(self, item: BatchedVariantBundle) -> list[str]: ...


@dataclass
class BatchedVariantBundleModelIdLengthRule:
    max_length: int

    def check(self, item: BatchedVariantBundle) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedVariantBundleRequiredNameRule:
    message: str

    def check(self, item: BatchedVariantBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedVariantBundleRequiredModelIdRule:
    message: str

    def check(self, item: BatchedVariantBundle) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedVariantBundleCodePrefixRule:
    prefix: str

    def check(self, item: BatchedVariantBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedVariantBundleRequiredFeatureNameRule:
    message: str

    def check(self, item: BatchedVariantBundle) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedVariantBundleNameLengthRule:
    max_length: int

    def check(self, item: BatchedVariantBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedVariantBundleValidator:
    """Runs every rule of a batched variant bundle."""

    rules: list[BatchedVariantBundleRule]

    def validate(self, item: BatchedVariantBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedVariantBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedVariantBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_variant_bundle_validator() -> BatchedVariantBundleValidator:
    return BatchedVariantBundleValidator(
        rules=[BatchedVariantBundleModelIdLengthRule(max_length=120), BatchedVariantBundleRequiredNameRule(message="batched variant bundle needs an entry"), BatchedVariantBundleRequiredModelIdRule(message="batched variant bundle needs an entry"), BatchedVariantBundleCodePrefixRule(prefix="X"), BatchedVariantBundleRequiredFeatureNameRule(message="batched variant bundle needs this field"), BatchedVariantBundleNameLengthRule(max_length=120)],
    )


class BatchedVariantBundleFactor(Protocol):
    """One step of the batched variant bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedVariantBundle, value: float) -> float: ...


@dataclass
class RoundingBatchedVariantBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedVariantBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBatchedVariantBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedVariantBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedVariantBundleRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: BatchedVariantBundle, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedBatchedVariantBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedVariantBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedVariantBundleEngine:
    """Runs the batched variant bundle steps in order and keeps a trace of each."""

    steps: list[BatchedVariantBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedVariantBundle) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedVariantBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_variant_bundle_engine(flags: Registry) -> BatchedVariantBundleEngine:
    return BatchedVariantBundleEngine(
        steps=[RoundingBatchedVariantBundleAdjuster(step=0.5), MinimumBatchedVariantBundleAdjuster(minimum=15.7), BatchedVariantBundleRetriesOffsetAdjuster(weight=1.57), FlaggedBatchedVariantBundleAdjuster(flags=flags, flag="batched-variant-bundle-tiered", percent=0.4)],
        trace=[],
        floor=0.3,
        ceiling=27022.1,
    )


def normalize_batched_variant_bundle_code(code: str) -> str:
    """Puts a batched variant bundle code in its canonical BVB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BVB-"):
        return clean
    return f"BVB-{clean.replace(' ', '-')}"


def batched_variant_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60452.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60452.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_batched_variant_bundle(score: float) -> str:
    """Names the band a batched variant bundle score falls in."""
    if score < 5.0:
        return "minimal"
    if score < 20.6:
        return "low"
    if score < 51.8:
        return "critical"
    return "medium"


def batched_variant_bundle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
