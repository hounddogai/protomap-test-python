"""Global training run overrides: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalTrainingRunOverrideStatus(StrEnum):
    """Where a global training run override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalTrainingRunOverride:
    """A global training run override. Its code is unique within a tenant."""

    code: str
    title: str
    maximum: float
    minimum: float
    region: str
    model_id: str
    archived: bool
    bytes_scanned: int
    partition: str
    tags: list[str]
    status: GlobalTrainingRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTrainingRunOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalTrainingRunOverrideStatus) -> bool:
        match self.status:
            case GlobalTrainingRunOverrideStatus.PROPOSED:
                return next_ == GlobalTrainingRunOverrideStatus.WITHDRAWN
            case GlobalTrainingRunOverrideStatus.APPROVED:
                return next_ == GlobalTrainingRunOverrideStatus.REJECTED or next_ == GlobalTrainingRunOverrideStatus.WITHDRAWN
            case GlobalTrainingRunOverrideStatus.REJECTED:
                return next_ == GlobalTrainingRunOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalTrainingRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global training run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(self.minimum + self.maximum, 2)

    def copy(self) -> GlobalTrainingRunOverride:
        return GlobalTrainingRunOverride(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            minimum=self.minimum,
            region=self.region,
            model_id=self.model_id,
            archived=self.archived,
            bytes_scanned=self.bytes_scanned,
            partition=self.partition,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_training_run_override(code: str, title: str) -> GlobalTrainingRunOverride:
    """Starts a global training run override in status proposed."""
    return GlobalTrainingRunOverride(
        code=code,
        title=title,
        maximum=0.0,
        minimum=0.0,
        region="",
        model_id="",
        archived=False,
        bytes_scanned=0,
        partition="",
        tags=[],
        status=GlobalTrainingRunOverrideStatus.PROPOSED,
    )


class GlobalTrainingRunOverrideRule(Protocol):
    """A rule a global training run override must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTrainingRunOverride) -> list[str]: ...


@dataclass
class GlobalTrainingRunOverrideArchivedGuardRule:
    limit: float

    def check(self, item: GlobalTrainingRunOverride) -> list[str]:
        if item.archived and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while archived"]
        return []


@dataclass
class GlobalTrainingRunOverrideAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: GlobalTrainingRunOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is too long"]
        return []


@dataclass
class GlobalTrainingRunOverrideRequiredCodeRule:
    message: str

    def check(self, item: GlobalTrainingRunOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTrainingRunOverrideRequiredModelIdRule:
    message: str

    def check(self, item: GlobalTrainingRunOverride) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTrainingRunOverrideMaximumRangeRule:
    min: float
    max: float

    def check(self, item: GlobalTrainingRunOverride) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalTrainingRunOverrideValidator:
    """Runs every rule of a global training run override."""

    rules: list[GlobalTrainingRunOverrideRule]

    def validate(self, item: GlobalTrainingRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalTrainingRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTrainingRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_training_run_override_validator() -> GlobalTrainingRunOverrideValidator:
    return GlobalTrainingRunOverrideValidator(
        rules=[GlobalTrainingRunOverrideArchivedGuardRule(limit=3.9), GlobalTrainingRunOverrideAllowedModelIdRule(allowed=[]), GlobalTrainingRunOverrideRequiredCodeRule(message="global training run override needs a value"), GlobalTrainingRunOverrideRequiredModelIdRule(message="global training run override needs a value"), GlobalTrainingRunOverrideMaximumRangeRule(min=9.3, max=530.8)],
    )


@dataclass
class GlobalTrainingRunOverrideReport:
    """Totals of global training run overrides by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_global_training_run_override_report(
    title: str,
    items: list[GlobalTrainingRunOverride],
    clock: Clock,
) -> GlobalTrainingRunOverrideReport:
    groups: dict[str, list[GlobalTrainingRunOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalTrainingRunOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return GlobalTrainingRunOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_global_training_run_override(score: float) -> str:
    """Names the band a global training run override score falls in."""
    if score < 71.2:
        return "high"
    if score < 81.8:
        return "watch"
    return "low"


def global_training_run_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_global_training_run_override_code(code: str) -> str:
    """Puts a global training run override code in its canonical GTRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTRO-"):
        return clean
    return f"GTRO-{clean.replace(' ', '-')}"


def global_training_run_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
