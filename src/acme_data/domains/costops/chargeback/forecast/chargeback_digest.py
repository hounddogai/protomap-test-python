"""Chargeback digests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ChargebackDigestStatus(StrEnum):
    """Where a chargeback digest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ChargebackDigest:
    """The record of a chargeback digest and its current status."""

    code: str
    label: str
    source: str
    checksum: str
    dataset_id: str
    active: bool
    score: float
    status: ChargebackDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackDigestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackDigestStatus) -> bool:
        match self.status:
            case ChargebackDigestStatus.CREATED:
                match next_:
                    case ChargebackDigestStatus.PUBLISHED | ChargebackDigestStatus.RETIRED:
                        return True
                return False
            case ChargebackDigestStatus.VALIDATED:
                match next_:
                    case ChargebackDigestStatus.PUBLISHED:
                        return True
                return False
            case ChargebackDigestStatus.PUBLISHED:
                match next_:
                    case ChargebackDigestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'chargeback digest'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ChargebackDigest:
        return ChargebackDigest(
            code=self.code,
            label=self.label,
            source=self.source,
            checksum=self.checksum,
            dataset_id=self.dataset_id,
            active=self.active,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_chargeback_digest(code: str, label: str) -> ChargebackDigest:
    """Starts a chargeback digest in status created."""
    return ChargebackDigest(
        code=code,
        label=label,
        source="",
        checksum="",
        dataset_id="",
        active=False,
        score=0.0,
        status=ChargebackDigestStatus.CREATED,
    )


class ChargebackDigestRule(Protocol):
    """A rule a chargeback digest must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackDigest) -> list[str]: ...


@dataclass
class ChargebackDigestRequiredChecksumRule:
    message: str

    def check(self, item: ChargebackDigest) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackDigestRequiredSourceRule:
    message: str

    def check(self, item: ChargebackDigest) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackDigestRequiredLabelRule:
    message: str

    def check(self, item: ChargebackDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackDigestRequiredCodeRule:
    message: str

    def check(self, item: ChargebackDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackDigestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ChargebackDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ChargebackDigestValidator:
    """Runs every rule of a chargeback digest."""

    rules: list[ChargebackDigestRule]

    def validate(self, item: ChargebackDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_digest_validator() -> ChargebackDigestValidator:
    return ChargebackDigestValidator(
        rules=[ChargebackDigestRequiredChecksumRule(message="chargeback digest needs an entry"), ChargebackDigestRequiredSourceRule(message="chargeback digest needs this field"), ChargebackDigestRequiredLabelRule(message="chargeback digest needs this field"), ChargebackDigestRequiredCodeRule(message="chargeback digest needs an entry"), ChargebackDigestAllowedCodeRule(allowed=["manual", "primary", "regional"])],
    )


class ChargebackDigestAdjuster(Protocol):
    """One step of the chargeback digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackDigest, value: float) -> float: ...


@dataclass
class CapChargebackDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceChargebackDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ChargebackDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ChargebackDigestScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ChargebackDigest, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedChargebackDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredChargebackDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChargebackDigestEngine:
    """Runs the chargeback digest steps in order and keeps a trace of each."""

    steps: list[ChargebackDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ChargebackDigest) -> float:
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

    def evaluate_all(self, items: list[ChargebackDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_chargeback_digest_engine(flags: Registry) -> ChargebackDigestEngine:
    return ChargebackDigestEngine(
        steps=[CapChargebackDigestAdjuster(cap=32066.0), SourceChargebackDigestAdjuster(factors={"south": 0.83}), ChargebackDigestScoreOffsetAdjuster(weight=0.28), FlaggedChargebackDigestAdjuster(flags=flags, flag="chargeback-digest-tiered", percent=6.3), TieredChargebackDigestAdjuster(bounds=[490.0, 1270.0, 8031.0], rates=[1.17, 1.09, 0.88])],
        trace=[],
        floor=1.4,
        ceiling=52752.7,
    )


def probe_chargeback_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("chargeback-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def chargeback_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def chargeback_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_chargeback_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
