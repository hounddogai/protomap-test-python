"""Pending guardrail snapshots: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingGuardrailSnapshotStatus(StrEnum):
    """Where a pending guardrail snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingGuardrailSnapshot:
    """One pending guardrail snapshot, with what the planners need to act on it."""

    code: str
    label: str
    sample_rate: float
    checksum: str
    created_at: int
    version: int
    revision: int
    cost: float
    weight: float
    rate: float
    tags: list[str]
    status: PendingGuardrailSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingGuardrailSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingGuardrailSnapshotStatus) -> bool:
        match self.status:
            case PendingGuardrailSnapshotStatus.PROPOSED:
                return next_ == PendingGuardrailSnapshotStatus.WITHDRAWN
            case PendingGuardrailSnapshotStatus.APPROVED:
                return next_ == PendingGuardrailSnapshotStatus.WITHDRAWN
            case PendingGuardrailSnapshotStatus.REJECTED:
                match next_:
                    case PendingGuardrailSnapshotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingGuardrailSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending guardrail snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(self.cost * self.rate, 2)

    def copy(self) -> PendingGuardrailSnapshot:
        return PendingGuardrailSnapshot(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            checksum=self.checksum,
            created_at=self.created_at,
            version=self.version,
            revision=self.revision,
            cost=self.cost,
            weight=self.weight,
            rate=self.rate,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_guardrail_snapshot(code: str, label: str) -> PendingGuardrailSnapshot:
    """Starts a pending guardrail snapshot in status proposed."""
    return PendingGuardrailSnapshot(
        code=code,
        label=label,
        sample_rate=0.0,
        checksum="",
        created_at=0,
        version=0,
        revision=0,
        cost=0.0,
        weight=0.0,
        rate=0.0,
        tags=[],
        status=PendingGuardrailSnapshotStatus.PROPOSED,
    )


class PendingGuardrailSnapshotRule(Protocol):
    """A rule a pending guardrail snapshot must pass. Check returns its problems, or none."""

    def check(self, item: PendingGuardrailSnapshot) -> list[str]: ...


@dataclass
class PendingGuardrailSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: PendingGuardrailSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingGuardrailSnapshotVersionRangeRule:
    min: int
    max: int

    def check(self, item: PendingGuardrailSnapshot) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingGuardrailSnapshotRequiredCodeRule:
    message: str

    def check(self, item: PendingGuardrailSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingGuardrailSnapshotAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: PendingGuardrailSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is below minimum"]
        return []


@dataclass
class PendingGuardrailSnapshotRequiredLabelRule:
    message: str

    def check(self, item: PendingGuardrailSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingGuardrailSnapshotTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PendingGuardrailSnapshot) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PendingGuardrailSnapshotValidator:
    """Runs every rule of a pending guardrail snapshot."""

    rules: list[PendingGuardrailSnapshotRule]

    def validate(self, item: PendingGuardrailSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingGuardrailSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingGuardrailSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_guardrail_snapshot_validator() -> PendingGuardrailSnapshotValidator:
    return PendingGuardrailSnapshotValidator(
        rules=[PendingGuardrailSnapshotCodeLengthRule(max_length=86400), PendingGuardrailSnapshotVersionRangeRule(min=64, max=1000), PendingGuardrailSnapshotRequiredCodeRule(message="pending guardrail snapshot needs a value"), PendingGuardrailSnapshotAllowedChecksumRule(allowed=["adaptive", "global", "pending"]), PendingGuardrailSnapshotRequiredLabelRule(message="pending guardrail snapshot needs a value"), PendingGuardrailSnapshotTagsLimitRule(max_count=3600, banned=["primary"])],
    )


class PendingGuardrailSnapshotAdjuster(Protocol):
    """One step of the pending guardrail snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingGuardrailSnapshot, value: float) -> float: ...


@dataclass
class RoundingPendingGuardrailSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingGuardrailSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPendingGuardrailSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingGuardrailSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingGuardrailSnapshotRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: PendingGuardrailSnapshot, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class PendingGuardrailSnapshotEngine:
    """Runs the pending guardrail snapshot steps in order and keeps a trace of each."""

    steps: list[PendingGuardrailSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingGuardrailSnapshot) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingGuardrailSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_guardrail_snapshot_engine() -> PendingGuardrailSnapshotEngine:
    return PendingGuardrailSnapshotEngine(
        steps=[RoundingPendingGuardrailSnapshotAdjuster(step=1.0), CapPendingGuardrailSnapshotAdjuster(cap=37769.0), PendingGuardrailSnapshotRevisionOffsetAdjuster(weight=1.53)],
        trace=[],
        floor=3.0,
        ceiling=6650.7,
    )


@dataclass
class PendingGuardrailSnapshotView:
    """How screens and exports show a pending guardrail snapshot."""

    code_text: str
    label_text: str
    sample_rate_text: str
    checksum: str
    created_at: str
    version_text: str
    revision_text: str
    cost_text: str
    weight: str
    rate_text: str
    status_label: str


def to_pending_guardrail_snapshot_view(item: PendingGuardrailSnapshot) -> PendingGuardrailSnapshotView:
    return PendingGuardrailSnapshotView(
        code_text=truncate(item.code, 40),
        label_text=truncate(item.label, 40),
        sample_rate_text=format(item.sample_rate, ".2f"),
        checksum=item.checksum,
        created_at=str(item.created_at),
        version_text=str(item.version),
        revision_text=str(item.revision),
        cost_text=format(item.cost, ".2f"),
        weight=format(item.weight, ".2f"),
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_guardrail_snapshot_views(
    items: list[PendingGuardrailSnapshot],
) -> list[PendingGuardrailSnapshotView]:
    views: list[PendingGuardrailSnapshotView] = []
    for item in items:
        views.append(to_pending_guardrail_snapshot_view(item))
    return views


def sum_pending_guardrail_snapshot_view(view: PendingGuardrailSnapshotView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_created_at = int(view.created_at)
    parsed_version = int(view.version_text)
    return parsed_sample_rate + float(parsed_created_at) + float(parsed_version)


@dataclass
class PendingGuardrailSnapshotReport:
    """Totals of pending guardrail snapshots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_pending_guardrail_snapshot_report(
    title: str,
    items: list[PendingGuardrailSnapshot],
    clock: Clock,
) -> PendingGuardrailSnapshotReport:
    groups: dict[str, list[PendingGuardrailSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingGuardrailSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return PendingGuardrailSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_pending_guardrail_snapshot(score: float) -> str:
    """Names the band a pending guardrail snapshot score falls in."""
    if score < 15.4:
        return "critical"
    if score < 44.2:
        return "watch"
    if score < 64.8:
        return "elevated"
    return "minimal"


def pending_guardrail_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_pending_guardrail_snapshot_code(code: str) -> str:
    """Puts a pending guardrail snapshot code in its canonical PGS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PGS-"):
        return clean
    return f"PGS-{clean.replace(' ', '-')}"
