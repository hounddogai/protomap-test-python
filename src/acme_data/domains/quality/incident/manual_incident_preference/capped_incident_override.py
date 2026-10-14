"""Capped incident overrides: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CappedIncidentOverrideStatus(StrEnum):
    """Where a capped incident override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedIncidentOverride:
    """The record of a capped incident override and its current status."""

    code: str
    title: str
    accuracy: float
    duration_minutes: int
    watermark: int
    status: CappedIncidentOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIncidentOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedIncidentOverrideStatus) -> bool:
        match self.status:
            case CappedIncidentOverrideStatus.NEW:
                match next_:
                    case CappedIncidentOverrideStatus.QUEUED:
                        return True
                return False
            case CappedIncidentOverrideStatus.QUEUED:
                match next_:
                    case CappedIncidentOverrideStatus.RUNNING | CappedIncidentOverrideStatus.FAILED:
                        return True
                return False
            case CappedIncidentOverrideStatus.RUNNING:
                return next_ == CappedIncidentOverrideStatus.FAILED
            case CappedIncidentOverrideStatus.DONE:
                match next_:
                    case CappedIncidentOverrideStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedIncidentOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped incident override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.watermark) + self.accuracy, 2)

    def copy(self) -> CappedIncidentOverride:
        return CappedIncidentOverride(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            duration_minutes=self.duration_minutes,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_incident_override(code: str, title: str) -> CappedIncidentOverride:
    """Starts a capped incident override in status new."""
    return CappedIncidentOverride(
        code=code,
        title=title,
        accuracy=0.0,
        duration_minutes=0,
        watermark=0,
        status=CappedIncidentOverrideStatus.NEW,
    )


class CappedIncidentOverrideRule(Protocol):
    """A rule a capped incident override must pass. Check returns its problems, or none."""

    def check(self, item: CappedIncidentOverride) -> list[str]: ...


@dataclass
class CappedIncidentOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedIncidentOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class CappedIncidentOverrideRequiredTitleRule:
    message: str

    def check(self, item: CappedIncidentOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIncidentOverrideRequiredCodeRule:
    message: str

    def check(self, item: CappedIncidentOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIncidentOverrideValidator:
    """Runs every rule of a capped incident override."""

    rules: list[CappedIncidentOverrideRule]

    def validate(self, item: CappedIncidentOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedIncidentOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIncidentOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_incident_override_validator() -> CappedIncidentOverrideValidator:
    return CappedIncidentOverrideValidator(
        rules=[CappedIncidentOverrideAllowedCodeRule(allowed=["adaptive", "global"]), CappedIncidentOverrideRequiredTitleRule(message="capped incident override needs a value"), CappedIncidentOverrideRequiredCodeRule(message="capped incident override needs an entry")],
    )


class CappedIncidentOverrideModifier(Protocol):
    """One step of the capped incident override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedIncidentOverride, value: float) -> float: ...


@dataclass
class FlaggedCappedIncidentOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedIncidentOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedIncidentOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedIncidentOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCappedIncidentOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedIncidentOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleCappedIncidentOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CappedIncidentOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedIncidentOverrideEngine:
    """Runs the capped incident override steps in order and keeps a trace of each."""

    steps: list[CappedIncidentOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedIncidentOverride) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[CappedIncidentOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_incident_override_engine(flags: Registry) -> CappedIncidentOverrideEngine:
    return CappedIncidentOverrideEngine(
        steps=[FlaggedCappedIncidentOverrideAdjuster(flags=flags, flag="capped-incident-override-global", percent=-4.3), MinimumCappedIncidentOverrideAdjuster(minimum=14.8), RoundingCappedIncidentOverrideAdjuster(step=0.05), TitleCappedIncidentOverrideAdjuster(factors={"online": 1.03, "south": 1.04, "east": 1.03})],
        trace=[],
        floor=1.8,
        ceiling=59882.2,
    )


@dataclass
class CappedIncidentOverrideView:
    """How screens and exports show a capped incident override."""

    code: str
    title: str
    accuracy: str
    duration_minutes: str
    watermark: str
    status_label: str


def to_capped_incident_override_view(item: CappedIncidentOverride) -> CappedIncidentOverrideView:
    return CappedIncidentOverrideView(
        code=item.code,
        title=item.title,
        accuracy=format(item.accuracy, ".2f"),
        duration_minutes=str(item.duration_minutes),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_capped_incident_override_views(items: list[CappedIncidentOverride]) -> list[CappedIncidentOverrideView]:
    views: list[CappedIncidentOverrideView] = []
    for item in items:
        views.append(to_capped_incident_override_view(item))
    return views


def sum_capped_incident_override_view(view: CappedIncidentOverrideView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_watermark = int(view.watermark)
    return parsed_accuracy + float(parsed_duration_minutes) + float(parsed_watermark)


def normalize_capped_incident_override_code(code: str) -> str:
    """Puts a capped incident override code in its canonical CIO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CIO-"):
        return clean
    return f"CIO-{clean.replace(' ', '-')}"


def capped_incident_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
