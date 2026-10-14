"""Primary mapping policies: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.throttle_request.rolling_throttle_request import (
    RollingThrottleRequest,
    normalize_rolling_throttle_request_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryMappingPolicyStatus(StrEnum):
    """Where a primary mapping policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryMappingPolicy:
    """A primary mapping policy as the mapping team keeps it."""

    code: str
    label: str
    attributes: dict[str, str]
    country: str
    amount: float
    ceiling: float
    tags: list[str]
    archived: bool
    retries: int
    active: bool
    category: str
    status: PrimaryMappingPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMappingPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMappingPolicyStatus) -> bool:
        match self.status:
            case PrimaryMappingPolicyStatus.OPEN:
                return next_ == PrimaryMappingPolicyStatus.IN_REVIEW or next_ == PrimaryMappingPolicyStatus.ARCHIVED
            case PrimaryMappingPolicyStatus.IN_REVIEW:
                match next_:
                    case PrimaryMappingPolicyStatus.RESOLVED | PrimaryMappingPolicyStatus.REOPENED:
                        return True
                return False
            case PrimaryMappingPolicyStatus.RESOLVED:
                return next_ == PrimaryMappingPolicyStatus.REOPENED
            case PrimaryMappingPolicyStatus.REOPENED:
                return next_ == PrimaryMappingPolicyStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryMappingPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary mapping policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.ceiling * self.amount, 2)

    def copy(self) -> PrimaryMappingPolicy:
        return PrimaryMappingPolicy(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            country=self.country,
            amount=self.amount,
            ceiling=self.ceiling,
            tags=self.tags,
            archived=self.archived,
            retries=self.retries,
            active=self.active,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_mapping_policy(code: str, label: str) -> PrimaryMappingPolicy:
    """Starts a primary mapping policy in status open."""
    return PrimaryMappingPolicy(
        code=code,
        label=label,
        attributes={},
        country="",
        amount=0.0,
        ceiling=0.0,
        tags=[],
        archived=False,
        retries=0,
        active=False,
        category="",
        status=PrimaryMappingPolicyStatus.OPEN,
    )


class PrimaryMappingPolicyModifier(Protocol):
    """One step of the primary mapping policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryMappingPolicy, value: float) -> float: ...


@dataclass
class PrimaryMappingPolicyCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: PrimaryMappingPolicy, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class MinimumPrimaryMappingPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryMappingPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryPrimaryMappingPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PrimaryMappingPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPrimaryMappingPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryMappingPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPrimaryMappingPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryMappingPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryMappingPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryMappingPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryMappingPolicyEngine:
    """Runs the primary mapping policy steps in order and keeps a trace of each."""

    steps: list[PrimaryMappingPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryMappingPolicy) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryMappingPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_mapping_policy_engine() -> PrimaryMappingPolicyEngine:
    return PrimaryMappingPolicyEngine(
        steps=[PrimaryMappingPolicyCeilingOffsetAdjuster(weight=1.97), MinimumPrimaryMappingPolicyAdjuster(minimum=21.7), CountryPrimaryMappingPolicyAdjuster(factors={"east": 0.8}), CapPrimaryMappingPolicyAdjuster(cap=41961.0), RoundingPrimaryMappingPolicyAdjuster(step=1.0), TieredPrimaryMappingPolicyAdjuster(bounds=[975.0, 5403.0, 8339.0, 8387.0], rates=[1.16, 0.81, 0.81, 1.16])],
        trace=[],
        floor=1.4,
        ceiling=8507.1,
    )


def primary_mapping_policy_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_primary_mapping_policy(score: float) -> str:
    """Names the band a primary mapping policy score falls in."""
    if score < 42.0:
        return "high"
    if score < 51.5:
        return "ok"
    if score < 92.3:
        return "elevated"
    return "medium"


def merge_primary_mapping_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rolling_throttle_requests_for_policy(items: list[RollingThrottleRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_primary_mapping_policies_from_request(items: list[RollingThrottleRequest]) -> list[PrimaryMappingPolicy]:
    out: list[PrimaryMappingPolicy] = []
    for item in items:
        derived = new_primary_mapping_policy(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_primary_mapping_policy(item: PrimaryMappingPolicy) -> str:
    return normalize_rolling_throttle_request_code(item.code)
