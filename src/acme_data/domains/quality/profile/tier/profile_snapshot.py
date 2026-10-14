"""Profile snapshots: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class ProfileSnapshotStatus(StrEnum):
    """Where a profile snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileSnapshot:
    """A profile snapshot as the profile team keeps it."""

    code: str
    title: str
    maximum: float
    owner_id: str
    feature_name: str
    discount: float
    limit: int
    ends_at: int
    status: ProfileSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileSnapshotStatus) -> bool:
        match self.status:
            case ProfileSnapshotStatus.NEW:
                match next_:
                    case ProfileSnapshotStatus.FAILED:
                        return True
                return False
            case ProfileSnapshotStatus.QUEUED:
                match next_:
                    case ProfileSnapshotStatus.DONE | ProfileSnapshotStatus.FAILED:
                        return True
                return False
            case ProfileSnapshotStatus.RUNNING:
                match next_:
                    case ProfileSnapshotStatus.DONE:
                        return True
                return False
            case ProfileSnapshotStatus.DONE:
                return next_ == ProfileSnapshotStatus.FAILED
        return False

    def move_to(self, next_: ProfileSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(self.discount + float(self.limit), 2)

    def copy(self) -> ProfileSnapshot:
        return ProfileSnapshot(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            owner_id=self.owner_id,
            feature_name=self.feature_name,
            discount=self.discount,
            limit=self.limit,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_snapshot(code: str, title: str) -> ProfileSnapshot:
    """Starts a profile snapshot in status new."""
    return ProfileSnapshot(
        code=code,
        title=title,
        maximum=0.0,
        owner_id="",
        feature_name="",
        discount=0.0,
        limit=0,
        ends_at=0,
        status=ProfileSnapshotStatus.NEW,
    )


class ProfileSnapshotAdjuster(Protocol):
    """One step of the profile snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileSnapshot, value: float) -> float: ...


@dataclass
class FlaggedProfileSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentProfileSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfileSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleProfileSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ProfileSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ProfileSnapshotEngine:
    """Runs the profile snapshot steps in order and keeps a trace of each."""

    steps: list[ProfileSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ProfileSnapshot) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_profile_snapshot_engine(flags: Registry) -> ProfileSnapshotEngine:
    return ProfileSnapshotEngine(
        steps=[FlaggedProfileSnapshotAdjuster(flags=flags, flag="profile-snapshot-fallback", percent=-1.2), PercentProfileSnapshotAdjuster(percent=-23.6), TitleProfileSnapshotAdjuster(factors={"online": 0.72, "north": 0.78, "west": 0.7})],
        trace=[],
        floor=4.3,
        ceiling=72423.3,
    )


@dataclass
class ProfileSnapshotView:
    """How screens and exports show a profile snapshot."""

    code_text: str
    title: str
    maximum: str
    owner_id: str
    feature_name: str
    discount: str
    limit: str
    ends_at_text: str
    status_label: str


def to_profile_snapshot_view(item: ProfileSnapshot) -> ProfileSnapshotView:
    return ProfileSnapshotView(
        code_text=item.code,
        title=truncate(item.title, 120),
        maximum=format(item.maximum, ".2f"),
        owner_id=item.owner_id,
        feature_name=item.feature_name,
        discount=format(item.discount, ".2f"),
        limit=str(item.limit),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_profile_snapshot_views(items: list[ProfileSnapshot]) -> list[ProfileSnapshotView]:
    views: list[ProfileSnapshotView] = []
    for item in items:
        views.append(to_profile_snapshot_view(item))
    return views


def sum_profile_snapshot_view(view: ProfileSnapshotView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_discount = float(view.discount)
    parsed_limit = int(view.limit)
    return parsed_maximum + parsed_discount + float(parsed_limit)


def profile_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_profile_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def profile_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74936.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74936.0:
            break
        spent += amount
        accepted += 1
    return accepted
