"""Capped export overrides: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedExportOverrideStatus(StrEnum):
    """Where a capped export override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedExportOverride:
    """A capped export override as the export team keeps it."""

    code: str
    name: str
    null_ratio: float
    floor_value: float
    reviewer: str
    source: str
    expires_at: int
    freshness_hours: int
    title: str
    batch_size: int
    ratio: float
    status: CappedExportOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExportOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedExportOverrideStatus) -> bool:
        match self.status:
            case CappedExportOverrideStatus.NEW:
                match next_:
                    case CappedExportOverrideStatus.QUEUED | CappedExportOverrideStatus.RUNNING:
                        return True
                return False
            case CappedExportOverrideStatus.QUEUED:
                match next_:
                    case CappedExportOverrideStatus.RUNNING:
                        return True
                return False
            case CappedExportOverrideStatus.RUNNING:
                return next_ == CappedExportOverrideStatus.DONE
            case CappedExportOverrideStatus.DONE:
                match next_:
                    case CappedExportOverrideStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedExportOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped export override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'capped export override'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.batch_size) * self.null_ratio, 2)

    def copy(self) -> CappedExportOverride:
        return CappedExportOverride(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            floor_value=self.floor_value,
            reviewer=self.reviewer,
            source=self.source,
            expires_at=self.expires_at,
            freshness_hours=self.freshness_hours,
            title=self.title,
            batch_size=self.batch_size,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_capped_export_override(code: str, name: str) -> CappedExportOverride:
    """Starts a capped export override in status new."""
    return CappedExportOverride(
        code=code,
        name=name,
        null_ratio=0.0,
        floor_value=0.0,
        reviewer="",
        source="",
        expires_at=0,
        freshness_hours=0,
        title="",
        batch_size=0,
        ratio=0.0,
        status=CappedExportOverrideStatus.NEW,
    )


class CappedExportOverrideAdjuster(Protocol):
    """One step of the capped export override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedExportOverride, value: float) -> float: ...


@dataclass
class CappedExportOverrideRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: CappedExportOverride, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class RoundingCappedExportOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedExportOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedExportOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedExportOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedExportOverrideEngine:
    """Runs the capped export override steps in order and keeps a trace of each."""

    steps: list[CappedExportOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedExportOverride) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[CappedExportOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_export_override_engine(flags: Registry) -> CappedExportOverrideEngine:
    return CappedExportOverrideEngine(
        steps=[CappedExportOverrideRatioOffsetAdjuster(weight=1.88), RoundingCappedExportOverrideAdjuster(step=1.0), FlaggedCappedExportOverrideAdjuster(flags=flags, flag="capped-export-override-seasonal", percent=4.4)],
        trace=[],
        floor=4.7,
        ceiling=25721.2,
    )


@dataclass
class CappedExportOverrideView:
    """How screens and exports show a capped export override."""

    code_text: str
    name_text: str
    null_ratio: str
    floor_value: str
    reviewer: str
    source_text: str
    expires_at_text: str
    freshness_hours_text: str
    title: str
    batch_size: str
    ratio: str
    status_label: str


def to_capped_export_override_view(item: CappedExportOverride) -> CappedExportOverrideView:
    return CappedExportOverrideView(
        code_text=item.code,
        name_text=item.name,
        null_ratio=format(item.null_ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        reviewer=item.reviewer,
        source_text=item.source,
        expires_at_text=str(item.expires_at),
        freshness_hours_text=str(item.freshness_hours),
        title=truncate(item.title, 80),
        batch_size=str(item.batch_size),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_export_override_views(items: list[CappedExportOverride]) -> list[CappedExportOverrideView]:
    views: list[CappedExportOverrideView] = []
    for item in items:
        views.append(to_capped_export_override_view(item))
    return views


def sum_capped_export_override_view(view: CappedExportOverrideView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_floor_value = float(view.floor_value)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_null_ratio + parsed_floor_value + float(parsed_expires_at)


def probe_capped_export_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-export-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_export_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
