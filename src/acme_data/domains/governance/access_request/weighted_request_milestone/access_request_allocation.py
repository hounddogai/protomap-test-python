"""Access request allocations: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class AccessRequestAllocationStatus(StrEnum):
    """Where a access request allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AccessRequestAllocation:
    """A access request allocation. Its code is unique within a tenant."""

    code: str
    name: str
    region: str
    updated_at: int
    weight: float
    status: AccessRequestAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestAllocationStatus) -> bool:
        match self.status:
            case AccessRequestAllocationStatus.CREATED:
                return next_ == AccessRequestAllocationStatus.VALIDATED or next_ == AccessRequestAllocationStatus.RETIRED
            case AccessRequestAllocationStatus.VALIDATED:
                match next_:
                    case AccessRequestAllocationStatus.PUBLISHED | AccessRequestAllocationStatus.RETIRED:
                        return True
                return False
            case AccessRequestAllocationStatus.PUBLISHED:
                match next_:
                    case AccessRequestAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_value(self) -> float:
        return round(self.weight * float(self.updated_at), 2)

    def copy(self) -> AccessRequestAllocation:
        return AccessRequestAllocation(
            code=self.code,
            name=self.name,
            region=self.region,
            updated_at=self.updated_at,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_access_request_allocation(code: str, name: str) -> AccessRequestAllocation:
    """Starts a access request allocation in status created."""
    return AccessRequestAllocation(
        code=code,
        name=name,
        region="",
        updated_at=0,
        weight=0.0,
        status=AccessRequestAllocationStatus.CREATED,
    )


class AccessRequestAllocationAdjuster(Protocol):
    """One step of the access request allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestAllocation, value: float) -> float: ...


@dataclass
class PercentAccessRequestAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAccessRequestAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AccessRequestAllocationUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: AccessRequestAllocation, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class AccessRequestAllocationEngine:
    """Runs the access request allocation steps in order and keeps a trace of each."""

    steps: list[AccessRequestAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AccessRequestAllocation) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[AccessRequestAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_access_request_allocation_engine() -> AccessRequestAllocationEngine:
    return AccessRequestAllocationEngine(
        steps=[PercentAccessRequestAllocationAdjuster(percent=-13.6), MinimumAccessRequestAllocationAdjuster(minimum=21.9), AccessRequestAllocationUpdatedAtOffsetAdjuster(weight=1.66)],
        trace=[],
        floor=0.3,
        ceiling=47838.1,
    )


@dataclass
class AccessRequestAllocationView:
    """How screens and exports show a access request allocation."""

    code: str
    name: str
    region: str
    updated_at: str
    weight_text: str
    status_label: str


def to_access_request_allocation_view(item: AccessRequestAllocation) -> AccessRequestAllocationView:
    return AccessRequestAllocationView(
        code=item.code,
        name=item.name,
        region=item.region,
        updated_at=str(item.updated_at),
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_allocation_views(items: list[AccessRequestAllocation]) -> list[AccessRequestAllocationView]:
    views: list[AccessRequestAllocationView] = []
    for item in items:
        views.append(to_access_request_allocation_view(item))
    return views


def sum_access_request_allocation_view(view: AccessRequestAllocationView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_weight = float(view.weight_text)
    return float(parsed_updated_at) + parsed_weight


def access_request_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_access_request_allocation(score: float) -> str:
    """Names the band a access request allocation score falls in."""
    if score < 37.7:
        return "low"
    if score < 58.7:
        return "ok"
    return "high"


def normalize_access_request_allocation_code(code: str) -> str:
    """Puts a access request allocation code in its canonical ARA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARA-"):
        return clean
    return f"ARA-{clean.replace(' ', '-')}"
