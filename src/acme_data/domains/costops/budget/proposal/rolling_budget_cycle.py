"""Rolling budget cycles: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.costops.storage_tier.tier_rollup.global_storage_tier_rollup import GlobalStorageTierRollup
from acme_data.domains.costops.storage_tier.tier_rollup.strict_storage_tier_summary import (
    strict_storage_tier_summary_bucket,
)
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingBudgetCycleStatus(StrEnum):
    """Where a rolling budget cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingBudgetCycle:
    """A rolling budget cycle. Its code is unique within a tenant."""

    code: str
    name: str
    attributes: dict[str, str]
    partition: str
    dataset_id: str
    score: float
    status: RollingBudgetCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingBudgetCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingBudgetCycleStatus) -> bool:
        match self.status:
            case RollingBudgetCycleStatus.IDLE:
                return next_ == RollingBudgetCycleStatus.WARMING or next_ == RollingBudgetCycleStatus.READY
            case RollingBudgetCycleStatus.WARMING:
                match next_:
                    case RollingBudgetCycleStatus.READY:
                        return True
                return False
            case RollingBudgetCycleStatus.READY:
                match next_:
                    case RollingBudgetCycleStatus.DRAINING | RollingBudgetCycleStatus.STOPPED:
                        return True
                return False
            case RollingBudgetCycleStatus.DRAINING:
                return next_ == RollingBudgetCycleStatus.STOPPED
        return False

    def move_to(self, next_: RollingBudgetCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling budget cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> RollingBudgetCycle:
        return RollingBudgetCycle(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            partition=self.partition,
            dataset_id=self.dataset_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_budget_cycle(code: str, name: str) -> RollingBudgetCycle:
    """Starts a rolling budget cycle in status idle."""
    return RollingBudgetCycle(
        code=code,
        name=name,
        attributes={},
        partition="",
        dataset_id="",
        score=0.0,
        status=RollingBudgetCycleStatus.IDLE,
    )


@dataclass
class RollingBudgetCycleView:
    """How screens and exports show a rolling budget cycle."""

    code: str
    name: str
    partition: str
    dataset_id: str
    score_text: str
    status_label: str


def to_rolling_budget_cycle_view(item: RollingBudgetCycle) -> RollingBudgetCycleView:
    return RollingBudgetCycleView(
        code=item.code,
        name=item.name,
        partition=item.partition,
        dataset_id=item.dataset_id,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_budget_cycle_views(items: list[RollingBudgetCycle]) -> list[RollingBudgetCycleView]:
    views: list[RollingBudgetCycleView] = []
    for item in items:
        views.append(to_rolling_budget_cycle_view(item))
    return views


def sum_rolling_budget_cycle_view(view: RollingBudgetCycleView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


def rolling_budget_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_rolling_budget_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-budget-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_rolling_budget_cycle_code(code: str) -> str:
    """Puts a rolling budget cycle code in its canonical RBC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RBC-"):
        return clean
    return f"RBC-{clean.replace(' ', '-')}"


def summarize_global_storage_tier_rollups_for_cycle(items: list[GlobalStorageTierRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_budget_cycles_from_rollup(items: list[GlobalStorageTierRollup]) -> list[RollingBudgetCycle]:
    out: list[RollingBudgetCycle] = []
    for item in items:
        derived = new_rolling_budget_cycle(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_rolling_budget_cycle(item: RollingBudgetCycle) -> str:
    return strict_storage_tier_summary_bucket(item.measured_value())
