"""Global shadow claims: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.view_draft.primary_feature_view_policy import (
    PrimaryFeatureViewPolicy,
    primary_feature_view_policy_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalShadowClaimStatus(StrEnum):
    """Where a global shadow claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalShadowClaim:
    """One global shadow claim, with what the planners need to act on it."""

    code: str
    name: str
    description: str
    model_id: str
    job_id: str
    weight: float
    channel: str
    country: str
    margin: float
    status: GlobalShadowClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalShadowClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalShadowClaimStatus) -> bool:
        match self.status:
            case GlobalShadowClaimStatus.PLANNED:
                match next_:
                    case GlobalShadowClaimStatus.IN_PROGRESS | GlobalShadowClaimStatus.CANCELLED:
                        return True
                return False
            case GlobalShadowClaimStatus.SCHEDULED:
                return next_ == GlobalShadowClaimStatus.IN_PROGRESS or next_ == GlobalShadowClaimStatus.CANCELLED
            case GlobalShadowClaimStatus.IN_PROGRESS:
                match next_:
                    case GlobalShadowClaimStatus.COMPLETED:
                        return True
                return False
            case GlobalShadowClaimStatus.COMPLETED:
                match next_:
                    case GlobalShadowClaimStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalShadowClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global shadow claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.margin * self.weight, 2)

    def copy(self) -> GlobalShadowClaim:
        return GlobalShadowClaim(
            code=self.code,
            name=self.name,
            description=self.description,
            model_id=self.model_id,
            job_id=self.job_id,
            weight=self.weight,
            channel=self.channel,
            country=self.country,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_shadow_claim(code: str, name: str) -> GlobalShadowClaim:
    """Starts a global shadow claim in status planned."""
    return GlobalShadowClaim(
        code=code,
        name=name,
        description="",
        model_id="",
        job_id="",
        weight=0.0,
        channel="",
        country="",
        margin=0.0,
        status=GlobalShadowClaimStatus.PLANNED,
    )


class GlobalShadowClaimStep(Protocol):
    """One step of the global shadow claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalShadowClaim, value: float) -> float: ...


@dataclass
class CapGlobalShadowClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalShadowClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlobalShadowClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalShadowClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalShadowClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalShadowClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedGlobalShadowClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalShadowClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalShadowClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalShadowClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalShadowClaimEngine:
    """Runs the global shadow claim steps in order and keeps a trace of each."""

    steps: list[GlobalShadowClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalShadowClaim) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[GlobalShadowClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_shadow_claim_engine(flags: Registry) -> GlobalShadowClaimEngine:
    return GlobalShadowClaimEngine(
        steps=[CapGlobalShadowClaimAdjuster(cap=1031.0), PercentGlobalShadowClaimAdjuster(percent=10.5), RoundingGlobalShadowClaimAdjuster(step=1.0), FlaggedGlobalShadowClaimAdjuster(flags=flags, flag="global-shadow-claim-manual", percent=4.5), MinimumGlobalShadowClaimAdjuster(minimum=49.9)],
        trace=[],
        floor=1.9,
        ceiling=55549.9,
    )


def merge_global_shadow_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_shadow_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def global_shadow_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_global_shadow_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-shadow-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_feature_view_policies_for_claim(items: list[PrimaryFeatureViewPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_global_shadow_claims_from_policy(items: list[PrimaryFeatureViewPolicy]) -> list[GlobalShadowClaim]:
    out: list[GlobalShadowClaim] = []
    for item in items:
        derived = new_global_shadow_claim(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_global_shadow_claim(item: GlobalShadowClaim) -> str:
    return primary_feature_view_policy_bucket(item.adjusted_exposure())
