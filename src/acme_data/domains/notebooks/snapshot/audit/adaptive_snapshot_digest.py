"""Adaptive snapshot digests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveSnapshotDigestStatus(StrEnum):
    """Where a adaptive snapshot digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveSnapshotDigest:
    """A adaptive snapshot digest as the snapshot team keeps it."""

    code: str
    name: str
    label: str
    timezone: str
    tags: list[str]
    checksum: str
    limit: int
    model_id: str
    cost: float
    status: AdaptiveSnapshotDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSnapshotDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSnapshotDigestStatus) -> bool:
        match self.status:
            case AdaptiveSnapshotDigestStatus.PROPOSED:
                match next_:
                    case AdaptiveSnapshotDigestStatus.APPROVED | AdaptiveSnapshotDigestStatus.REJECTED:
                        return True
                return False
            case AdaptiveSnapshotDigestStatus.APPROVED:
                match next_:
                    case AdaptiveSnapshotDigestStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveSnapshotDigestStatus.REJECTED:
                match next_:
                    case AdaptiveSnapshotDigestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveSnapshotDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive snapshot digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.limit) + self.cost, 2)

    def copy(self) -> AdaptiveSnapshotDigest:
        return AdaptiveSnapshotDigest(
            code=self.code,
            name=self.name,
            label=self.label,
            timezone=self.timezone,
            tags=self.tags,
            checksum=self.checksum,
            limit=self.limit,
            model_id=self.model_id,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_snapshot_digest(code: str, name: str) -> AdaptiveSnapshotDigest:
    """Starts a adaptive snapshot digest in status proposed."""
    return AdaptiveSnapshotDigest(
        code=code,
        name=name,
        label="",
        timezone="",
        tags=[],
        checksum="",
        limit=0,
        model_id="",
        cost=0.0,
        status=AdaptiveSnapshotDigestStatus.PROPOSED,
    )


class AdaptiveSnapshotDigestRule(Protocol):
    """A rule a adaptive snapshot digest must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSnapshotDigest) -> list[str]: ...


@dataclass
class AdaptiveSnapshotDigestCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveSnapshotDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSnapshotDigestCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveSnapshotDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveSnapshotDigestTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: AdaptiveSnapshotDigest) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class AdaptiveSnapshotDigestValidator:
    """Runs every rule of a adaptive snapshot digest."""

    rules: list[AdaptiveSnapshotDigestRule]

    def validate(self, item: AdaptiveSnapshotDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveSnapshotDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSnapshotDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_snapshot_digest_validator() -> AdaptiveSnapshotDigestValidator:
    return AdaptiveSnapshotDigestValidator(
        rules=[AdaptiveSnapshotDigestCodeLengthRule(max_length=80), AdaptiveSnapshotDigestCodePrefixRule(prefix="OPS"), AdaptiveSnapshotDigestTagsLimitRule(max_count=64, banned=["capped", "regional", "legacy"])],
    )


class AdaptiveSnapshotDigestStep(Protocol):
    """One step of the adaptive snapshot digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveSnapshotDigest, value: float) -> float: ...


@dataclass
class NameAdaptiveSnapshotDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveSnapshotDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveSnapshotDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveSnapshotDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveSnapshotDigestLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: AdaptiveSnapshotDigest, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class MinimumAdaptiveSnapshotDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveSnapshotDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveSnapshotDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveSnapshotDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveSnapshotDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveSnapshotDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveSnapshotDigestEngine:
    """Runs the adaptive snapshot digest steps in order and keeps a trace of each."""

    steps: list[AdaptiveSnapshotDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveSnapshotDigest) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveSnapshotDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_snapshot_digest_engine() -> AdaptiveSnapshotDigestEngine:
    return AdaptiveSnapshotDigestEngine(
        steps=[NameAdaptiveSnapshotDigestAdjuster(factors={"north": 0.98, "west": 0.7, "online": 0.79}), CapAdaptiveSnapshotDigestAdjuster(cap=4702.0), AdaptiveSnapshotDigestLimitOffsetAdjuster(weight=0.86), MinimumAdaptiveSnapshotDigestAdjuster(minimum=48.6), RoundingAdaptiveSnapshotDigestAdjuster(step=0.1), PercentAdaptiveSnapshotDigestAdjuster(percent=-14.8)],
        trace=[],
        floor=1.4,
        ceiling=50100.7,
    )


def adaptive_snapshot_digest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_adaptive_snapshot_digest_code(code: str) -> str:
    """Puts a adaptive snapshot digest code in its canonical ASD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASD-"):
        return clean
    return f"ASD-{clean.replace(' ', '-')}"


def classify_adaptive_snapshot_digest(score: float) -> str:
    """Names the band a adaptive snapshot digest score falls in."""
    if score < 2.6:
        return "low"
    if score < 20.5:
        return "minimal"
    if score < 33.1:
        return "ok"
    return "watch"


def adaptive_snapshot_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31814.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31814.0:
            break
        spent += amount
        accepted += 1
    return accepted
