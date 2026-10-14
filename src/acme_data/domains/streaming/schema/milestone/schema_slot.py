"""Schema slots: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class SchemaSlotStatus(StrEnum):
    """Where a schema slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SchemaSlot:
    """A schema slot as the schema team keeps it."""

    code: str
    label: str
    phone: str
    version: int
    dataset_id: str
    capacity: int
    contact_email: str
    ends_at: int
    status: SchemaSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SchemaSlotStatus) -> bool:
        match self.status:
            case SchemaSlotStatus.IDLE:
                match next_:
                    case SchemaSlotStatus.WARMING | SchemaSlotStatus.READY:
                        return True
                return False
            case SchemaSlotStatus.WARMING:
                match next_:
                    case SchemaSlotStatus.STOPPED:
                        return True
                return False
            case SchemaSlotStatus.READY:
                return next_ == SchemaSlotStatus.DRAINING or next_ == SchemaSlotStatus.STOPPED
            case SchemaSlotStatus.DRAINING:
                match next_:
                    case SchemaSlotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_load(self) -> float:
        return round(float(self.capacity) - float(self.ends_at), 2)

    def copy(self) -> SchemaSlot:
        return SchemaSlot(
            code=self.code,
            label=self.label,
            phone=self.phone,
            version=self.version,
            dataset_id=self.dataset_id,
            capacity=self.capacity,
            contact_email=self.contact_email,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schema_slot(code: str, label: str) -> SchemaSlot:
    """Starts a schema slot in status idle."""
    return SchemaSlot(
        code=code,
        label=label,
        phone="",
        version=0,
        dataset_id="",
        capacity=0,
        contact_email="",
        ends_at=0,
        status=SchemaSlotStatus.IDLE,
    )


class SchemaSlotAdjuster(Protocol):
    """One step of the schema slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaSlot, value: float) -> float: ...


@dataclass
class SchemaSlotCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: SchemaSlot, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class FlaggedSchemaSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSchemaSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSchemaSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSchemaSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchemaSlotEngine:
    """Runs the schema slot steps in order and keeps a trace of each."""

    steps: list[SchemaSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaSlot) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_slot_engine(flags: Registry) -> SchemaSlotEngine:
    return SchemaSlotEngine(
        steps=[SchemaSlotCapacityOffsetAdjuster(weight=0.71), FlaggedSchemaSlotAdjuster(flags=flags, flag="schema-slot-primary", percent=-0.5), MinimumSchemaSlotAdjuster(minimum=13.9), CapSchemaSlotAdjuster(cap=26861.0), PercentSchemaSlotAdjuster(percent=5.5)],
        trace=[],
        floor=4.9,
        ceiling=62998.5,
    )


@dataclass
class SchemaSlotView:
    """How screens and exports show a schema slot."""

    code: str
    label: str
    phone: str
    version: str
    dataset_id_text: str
    capacity_text: str
    contact_email: str
    ends_at: str
    status_label: str


def to_schema_slot_view(item: SchemaSlot) -> SchemaSlotView:
    return SchemaSlotView(
        code=item.code,
        label=item.label,
        phone=item.phone,
        version=str(item.version),
        dataset_id_text=item.dataset_id,
        capacity_text=str(item.capacity),
        contact_email=item.contact_email,
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_schema_slot_views(items: list[SchemaSlot]) -> list[SchemaSlotView]:
    views: list[SchemaSlotView] = []
    for item in items:
        views.append(to_schema_slot_view(item))
    return views


def sum_schema_slot_view(view: SchemaSlotView) -> float:
    parsed_version = int(view.version)
    parsed_capacity = int(view.capacity_text)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_version) + float(parsed_capacity) + float(parsed_ends_at)


def classify_schema_slot(score: float) -> str:
    """Names the band a schema slot score falls in."""
    if score < 72.0:
        return "high"
    if score < 80.5:
        return "minimal"
    if score < 97.4:
        return "watch"
    if score < 98.2:
        return "elevated"
    return "medium"


def schema_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
