"""Global certification policies: the record, its calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalCertificationPolicyStatus(StrEnum):
    """Where a global certification policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalCertificationPolicy:
    """One global certification policy, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    updated_at: int
    window_days: int
    model_id: str
    approved: bool
    accuracy: float
    status: GlobalCertificationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCertificationPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalCertificationPolicyStatus) -> bool:
        match self.status:
            case GlobalCertificationPolicyStatus.PLANNED:
                match next_:
                    case GlobalCertificationPolicyStatus.IN_PROGRESS:
                        return True
                return False
            case GlobalCertificationPolicyStatus.SCHEDULED:
                return next_ == GlobalCertificationPolicyStatus.CANCELLED
            case GlobalCertificationPolicyStatus.IN_PROGRESS:
                return next_ == GlobalCertificationPolicyStatus.COMPLETED or next_ == GlobalCertificationPolicyStatus.CANCELLED
            case GlobalCertificationPolicyStatus.COMPLETED:
                match next_:
                    case GlobalCertificationPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalCertificationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global certification policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_total(self) -> float:
        return round(self.accuracy * float(self.window_days), 2)

    def copy(self) -> GlobalCertificationPolicy:
        return GlobalCertificationPolicy(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            updated_at=self.updated_at,
            window_days=self.window_days,
            model_id=self.model_id,
            approved=self.approved,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_certification_policy(code: str, title: str) -> GlobalCertificationPolicy:
    """Starts a global certification policy in status planned."""
    return GlobalCertificationPolicy(
        code=code,
        title=title,
        owner_team="",
        updated_at=0,
        window_days=0,
        model_id="",
        approved=False,
        accuracy=0.0,
        status=GlobalCertificationPolicyStatus.PLANNED,
    )


class GlobalCertificationPolicyModifier(Protocol):
    """One step of the global certification policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCertificationPolicy, value: float) -> float: ...


@dataclass
class MinimumGlobalCertificationPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalCertificationPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingGlobalCertificationPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCertificationPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedGlobalCertificationPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCertificationPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalCertificationPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalCertificationPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalCertificationPolicyAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: GlobalCertificationPolicy, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class OwnerTeamGlobalCertificationPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: GlobalCertificationPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalCertificationPolicyEngine:
    """Runs the global certification policy steps in order and keeps a trace of each."""

    steps: list[GlobalCertificationPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalCertificationPolicy) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[GlobalCertificationPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_certification_policy_engine(flags: Registry) -> GlobalCertificationPolicyEngine:
    return GlobalCertificationPolicyEngine(
        steps=[MinimumGlobalCertificationPolicyAdjuster(minimum=24.4), RoundingGlobalCertificationPolicyAdjuster(step=5.0), FlaggedGlobalCertificationPolicyAdjuster(flags=flags, flag="global-certification-policy-strict", percent=-5.4), CapGlobalCertificationPolicyAdjuster(cap=19962.0), GlobalCertificationPolicyAccuracyOffsetAdjuster(weight=1.57), OwnerTeamGlobalCertificationPolicyAdjuster(factors={"west": 1.34})],
        trace=[],
        floor=2.7,
        ceiling=85937.3,
    )


def global_certification_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61659.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61659.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_global_certification_policy(score: float) -> str:
    """Names the band a global certification policy score falls in."""
    if score < 24.1:
        return "high"
    if score < 83.0:
        return "ok"
    return "watch"


def merge_global_certification_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_global_certification_policy_code(code: str) -> str:
    """Puts a global certification policy code in its canonical GCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCP-"):
        return clean
    return f"GCP-{clean.replace(' ', '-')}"
