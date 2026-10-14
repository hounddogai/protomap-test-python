"""Seasonal replay bundles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class SeasonalReplayBundleStatus(StrEnum):
    """Where a seasonal replay bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalReplayBundle:
    """A seasonal replay bundle. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    archived: bool
    locale: str
    status: SeasonalReplayBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalReplayBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalReplayBundleStatus) -> bool:
        match self.status:
            case SeasonalReplayBundleStatus.NEW:
                match next_:
                    case SeasonalReplayBundleStatus.FAILED:
                        return True
                return False
            case SeasonalReplayBundleStatus.QUEUED:
                match next_:
                    case SeasonalReplayBundleStatus.RUNNING | SeasonalReplayBundleStatus.FAILED:
                        return True
                return False
            case SeasonalReplayBundleStatus.RUNNING:
                match next_:
                    case SeasonalReplayBundleStatus.DONE:
                        return True
                return False
            case SeasonalReplayBundleStatus.DONE:
                match next_:
                    case SeasonalReplayBundleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalReplayBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal replay bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal replay bundle'} {self.code}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> SeasonalReplayBundle:
        return SeasonalReplayBundle(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            archived=self.archived,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_replay_bundle(code: str, title: str) -> SeasonalReplayBundle:
    """Starts a seasonal replay bundle in status new."""
    return SeasonalReplayBundle(
        code=code,
        title=title,
        threshold=0.0,
        archived=False,
        locale="",
        status=SeasonalReplayBundleStatus.NEW,
    )


class SeasonalReplayBundleRule(Protocol):
    """A rule a seasonal replay bundle must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalReplayBundle) -> list[str]: ...


@dataclass
class SeasonalReplayBundleRequiredLocaleRule:
    message: str

    def check(self, item: SeasonalReplayBundle) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalReplayBundleAllowedTitleRule:
    allowed: list[str]

    def check(self, item: SeasonalReplayBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class SeasonalReplayBundleArchivedGuardRule:
    limit: float

    def check(self, item: SeasonalReplayBundle) -> list[str]:
        if item.archived and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while archived"]
        return []


@dataclass
class SeasonalReplayBundleLocaleLengthRule:
    max_length: int

    def check(self, item: SeasonalReplayBundle) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalReplayBundleValidator:
    """Runs every rule of a seasonal replay bundle."""

    rules: list[SeasonalReplayBundleRule]

    def validate(self, item: SeasonalReplayBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalReplayBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalReplayBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_replay_bundle_validator() -> SeasonalReplayBundleValidator:
    return SeasonalReplayBundleValidator(
        rules=[SeasonalReplayBundleRequiredLocaleRule(message="seasonal replay bundle needs an entry"), SeasonalReplayBundleAllowedTitleRule(allowed=["lenient"]), SeasonalReplayBundleArchivedGuardRule(limit=1.6), SeasonalReplayBundleLocaleLengthRule(max_length=64)],
    )


class SeasonalReplayBundleModifier(Protocol):
    """One step of the seasonal replay bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalReplayBundle, value: float) -> float: ...


@dataclass
class CapSeasonalReplayBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalReplayBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalReplayBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalReplayBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalReplayBundleThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: SeasonalReplayBundle, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class RoundingSeasonalReplayBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalReplayBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalReplayBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalReplayBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalReplayBundleEngine:
    """Runs the seasonal replay bundle steps in order and keeps a trace of each."""

    steps: list[SeasonalReplayBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalReplayBundle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalReplayBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_replay_bundle_engine() -> SeasonalReplayBundleEngine:
    return SeasonalReplayBundleEngine(
        steps=[CapSeasonalReplayBundleAdjuster(cap=42238.0), TieredSeasonalReplayBundleAdjuster(bounds=[2636.0, 3728.0, 8016.0], rates=[1.14, 0.85, 0.84]), SeasonalReplayBundleThresholdOffsetAdjuster(weight=1.33), RoundingSeasonalReplayBundleAdjuster(step=0.1), PercentSeasonalReplayBundleAdjuster(percent=19.9)],
        trace=[],
        floor=1.2,
        ceiling=34364.6,
    )


@dataclass
class SeasonalReplayBundleView:
    """How screens and exports show a seasonal replay bundle."""

    code: str
    title_text: str
    threshold: str
    archived: str
    locale: str
    status_label: str


def to_seasonal_replay_bundle_view(item: SeasonalReplayBundle) -> SeasonalReplayBundleView:
    return SeasonalReplayBundleView(
        code=item.code,
        title_text=item.title,
        threshold=format(item.threshold, ".2f"),
        archived=f"{item.archived}",
        locale=truncate(item.locale, 80),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_replay_bundle_views(items: list[SeasonalReplayBundle]) -> list[SeasonalReplayBundleView]:
    views: list[SeasonalReplayBundleView] = []
    for item in items:
        views.append(to_seasonal_replay_bundle_view(item))
    return views


def sum_seasonal_replay_bundle_view(view: SeasonalReplayBundleView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


def classify_seasonal_replay_bundle(score: float) -> str:
    """Names the band a seasonal replay bundle score falls in."""
    if score < 57.1:
        return "minimal"
    if score < 98.3:
        return "elevated"
    return "low"


def merge_seasonal_replay_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
