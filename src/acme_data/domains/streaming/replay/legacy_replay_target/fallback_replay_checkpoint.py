"""Fallback replay checkpoints: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackReplayCheckpointStatus(StrEnum):
    """Where a fallback replay checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackReplayCheckpoint:
    """One fallback replay checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    archived: bool
    tags: list[str]
    retries: int
    rate: float
    model_id: str
    category: str
    status: FallbackReplayCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackReplayCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackReplayCheckpointStatus) -> bool:
        match self.status:
            case FallbackReplayCheckpointStatus.NEW:
                return next_ == FallbackReplayCheckpointStatus.RUNNING
            case FallbackReplayCheckpointStatus.QUEUED:
                return next_ == FallbackReplayCheckpointStatus.DONE or next_ == FallbackReplayCheckpointStatus.FAILED
            case FallbackReplayCheckpointStatus.RUNNING:
                return next_ == FallbackReplayCheckpointStatus.DONE or next_ == FallbackReplayCheckpointStatus.FAILED
            case FallbackReplayCheckpointStatus.DONE:
                return next_ == FallbackReplayCheckpointStatus.FAILED
        return False

    def move_to(self, next_: FallbackReplayCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback replay checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback replay checkpoint'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(self.rate + float(self.quantity), 2)

    def copy(self) -> FallbackReplayCheckpoint:
        return FallbackReplayCheckpoint(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            archived=self.archived,
            tags=self.tags,
            retries=self.retries,
            rate=self.rate,
            model_id=self.model_id,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_replay_checkpoint(code: str, label: str) -> FallbackReplayCheckpoint:
    """Starts a fallback replay checkpoint in status new."""
    return FallbackReplayCheckpoint(
        code=code,
        label=label,
        quantity=0,
        archived=False,
        tags=[],
        retries=0,
        rate=0.0,
        model_id="",
        category="",
        status=FallbackReplayCheckpointStatus.NEW,
    )


class FallbackReplayCheckpointRule(Protocol):
    """A rule a fallback replay checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: FallbackReplayCheckpoint) -> list[str]: ...


@dataclass
class FallbackReplayCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: FallbackReplayCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackReplayCheckpointTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: FallbackReplayCheckpoint) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class FallbackReplayCheckpointRetriesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackReplayCheckpoint) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackReplayCheckpointAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: FallbackReplayCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is above maximum"]
        return []


@dataclass
class FallbackReplayCheckpointQuantityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackReplayCheckpoint) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackReplayCheckpointValidator:
    """Runs every rule of a fallback replay checkpoint."""

    rules: list[FallbackReplayCheckpointRule]

    def validate(self, item: FallbackReplayCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackReplayCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackReplayCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_replay_checkpoint_validator() -> FallbackReplayCheckpointValidator:
    return FallbackReplayCheckpointValidator(
        rules=[FallbackReplayCheckpointCodeLengthRule(max_length=64), FallbackReplayCheckpointTagsLimitRule(max_count=32, banned=["manual", "strict"]), FallbackReplayCheckpointRetriesRangeRule(min=80, max=120), FallbackReplayCheckpointAllowedCategoryRule(allowed=["weighted", "default", "default"]), FallbackReplayCheckpointQuantityRangeRule(min=80, max=3600)],
    )


class FallbackReplayCheckpointAdjuster(Protocol):
    """One step of the fallback replay checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackReplayCheckpoint, value: float) -> float: ...


@dataclass
class FallbackReplayCheckpointQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: FallbackReplayCheckpoint, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class FlaggedFallbackReplayCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackReplayCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackReplayCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackReplayCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackReplayCheckpointEngine:
    """Runs the fallback replay checkpoint steps in order and keeps a trace of each."""

    steps: list[FallbackReplayCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackReplayCheckpoint) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackReplayCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_replay_checkpoint_engine(flags: Registry) -> FallbackReplayCheckpointEngine:
    return FallbackReplayCheckpointEngine(
        steps=[FallbackReplayCheckpointQuantityOffsetAdjuster(weight=1.27), FlaggedFallbackReplayCheckpointAdjuster(flags=flags, flag="fallback-replay-checkpoint-global", percent=6.8), RoundingFallbackReplayCheckpointAdjuster(step=0.5)],
        trace=[],
        floor=1.2,
        ceiling=3097.2,
    )


@dataclass
class FallbackReplayCheckpointView:
    """How screens and exports show a fallback replay checkpoint."""

    code_text: str
    label_text: str
    quantity: str
    archived_text: str
    retries_text: str
    rate_text: str
    model_id_text: str
    category: str
    status_label: str


def to_fallback_replay_checkpoint_view(item: FallbackReplayCheckpoint) -> FallbackReplayCheckpointView:
    return FallbackReplayCheckpointView(
        code_text=item.code,
        label_text=item.label,
        quantity=str(item.quantity),
        archived_text=f"{item.archived}",
        retries_text=str(item.retries),
        rate_text=format(item.rate, ".2f"),
        model_id_text=item.model_id,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_replay_checkpoint_views(
    items: list[FallbackReplayCheckpoint],
) -> list[FallbackReplayCheckpointView]:
    views: list[FallbackReplayCheckpointView] = []
    for item in items:
        views.append(to_fallback_replay_checkpoint_view(item))
    return views


def sum_fallback_replay_checkpoint_view(view: FallbackReplayCheckpointView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_retries = int(view.retries_text)
    parsed_rate = float(view.rate_text)
    return float(parsed_quantity) + float(parsed_retries) + parsed_rate


@dataclass
class FallbackReplayCheckpointReport:
    """Totals of fallback replay checkpoints by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_replay_checkpoint_report(
    title: str,
    items: list[FallbackReplayCheckpoint],
    clock: Clock,
) -> FallbackReplayCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackReplayCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_replay_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def fallback_replay_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42063.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42063.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_fallback_replay_checkpoint_code(code: str) -> str:
    """Puts a fallback replay checkpoint code in its canonical FRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FRC-"):
        return clean
    return f"FRC-{clean.replace(' ', '-')}"
