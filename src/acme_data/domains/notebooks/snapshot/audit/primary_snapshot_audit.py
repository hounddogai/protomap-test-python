"""Primary snapshot audits: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.adjustment.capped_schedule_mapping import CappedScheduleMapping
from acme_data.domains.notebooks.schedule.adjustment.schedule_adjustment import normalize_schedule_adjustment_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimarySnapshotAuditStatus(StrEnum):
    """Where a primary snapshot audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimarySnapshotAudit:
    """The record of a primary snapshot audit and its current status."""

    code: str
    name: str
    threshold: float
    freshness_hours: int
    country: str
    contact_email: str
    version: int
    status: PrimarySnapshotAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySnapshotAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimarySnapshotAuditStatus) -> bool:
        match self.status:
            case PrimarySnapshotAuditStatus.IDLE:
                return next_ == PrimarySnapshotAuditStatus.WARMING
            case PrimarySnapshotAuditStatus.WARMING:
                match next_:
                    case PrimarySnapshotAuditStatus.READY:
                        return True
                return False
            case PrimarySnapshotAuditStatus.READY:
                return next_ == PrimarySnapshotAuditStatus.DRAINING or next_ == PrimarySnapshotAuditStatus.STOPPED
            case PrimarySnapshotAuditStatus.DRAINING:
                return next_ == PrimarySnapshotAuditStatus.STOPPED
        return False

    def move_to(self, next_: PrimarySnapshotAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary snapshot audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(float(self.version) + float(self.freshness_hours), 2)

    def copy(self) -> PrimarySnapshotAudit:
        return PrimarySnapshotAudit(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            freshness_hours=self.freshness_hours,
            country=self.country,
            contact_email=self.contact_email,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_snapshot_audit(code: str, name: str) -> PrimarySnapshotAudit:
    """Starts a primary snapshot audit in status idle."""
    return PrimarySnapshotAudit(
        code=code,
        name=name,
        threshold=0.0,
        freshness_hours=0,
        country="",
        contact_email="",
        version=0,
        status=PrimarySnapshotAuditStatus.IDLE,
    )


class PrimarySnapshotAuditRule(Protocol):
    """A rule a primary snapshot audit must pass. Check returns its problems, or none."""

    def check(self, item: PrimarySnapshotAudit) -> list[str]: ...


@dataclass
class PrimarySnapshotAuditContactEmailLengthRule:
    max_length: int

    def check(self, item: PrimarySnapshotAudit) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySnapshotAuditCodeLengthRule:
    max_length: int

    def check(self, item: PrimarySnapshotAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySnapshotAuditRequiredCountryRule:
    message: str

    def check(self, item: PrimarySnapshotAudit) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySnapshotAuditCountryLengthRule:
    max_length: int

    def check(self, item: PrimarySnapshotAudit) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySnapshotAuditNameLengthRule:
    max_length: int

    def check(self, item: PrimarySnapshotAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySnapshotAuditVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimarySnapshotAudit) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimarySnapshotAuditValidator:
    """Runs every rule of a primary snapshot audit."""

    rules: list[PrimarySnapshotAuditRule]

    def validate(self, item: PrimarySnapshotAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimarySnapshotAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimarySnapshotAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_snapshot_audit_validator() -> PrimarySnapshotAuditValidator:
    return PrimarySnapshotAuditValidator(
        rules=[PrimarySnapshotAuditContactEmailLengthRule(max_length=1000), PrimarySnapshotAuditCodeLengthRule(max_length=3600), PrimarySnapshotAuditRequiredCountryRule(message="primary snapshot audit needs a value"), PrimarySnapshotAuditCountryLengthRule(max_length=32), PrimarySnapshotAuditNameLengthRule(max_length=32), PrimarySnapshotAuditVersionRangeRule(min=64, max=255)],
    )


class PrimarySnapshotAuditFactor(Protocol):
    """One step of the primary snapshot audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimarySnapshotAudit, value: float) -> float: ...


@dataclass
class PrimarySnapshotAuditVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: PrimarySnapshotAudit, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class FlaggedPrimarySnapshotAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimarySnapshotAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPrimarySnapshotAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimarySnapshotAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimarySnapshotAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimarySnapshotAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimarySnapshotAuditEngine:
    """Runs the primary snapshot audit steps in order and keeps a trace of each."""

    steps: list[PrimarySnapshotAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimarySnapshotAudit) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimarySnapshotAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_snapshot_audit_engine(flags: Registry) -> PrimarySnapshotAuditEngine:
    return PrimarySnapshotAuditEngine(
        steps=[PrimarySnapshotAuditVersionOffsetAdjuster(weight=1.52), FlaggedPrimarySnapshotAuditAdjuster(flags=flags, flag="primary-snapshot-audit-scheduled", percent=-1.6), PercentPrimarySnapshotAuditAdjuster(percent=11.3), TieredPrimarySnapshotAuditAdjuster(bounds=[3040.0, 4881.0, 8034.0, 8627.0], rates=[0.87, 0.84, 1.02, 0.92])],
        trace=[],
        floor=0.6,
        ceiling=7488.7,
    )


@dataclass
class PrimarySnapshotAuditView:
    """How screens and exports show a primary snapshot audit."""

    code: str
    name: str
    threshold: str
    freshness_hours: str
    country: str
    contact_email_text: str
    version_text: str
    status_label: str


def to_primary_snapshot_audit_view(item: PrimarySnapshotAudit) -> PrimarySnapshotAuditView:
    return PrimarySnapshotAuditView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 64),
        threshold=format(item.threshold, ".2f"),
        freshness_hours=str(item.freshness_hours),
        country=item.country,
        contact_email_text=item.contact_email,
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_primary_snapshot_audit_views(items: list[PrimarySnapshotAudit]) -> list[PrimarySnapshotAuditView]:
    views: list[PrimarySnapshotAuditView] = []
    for item in items:
        views.append(to_primary_snapshot_audit_view(item))
    return views


def sum_primary_snapshot_audit_view(view: PrimarySnapshotAuditView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_version = int(view.version_text)
    return parsed_threshold + float(parsed_freshness_hours) + float(parsed_version)


@dataclass
class PrimarySnapshotAuditReport:
    """Totals of primary snapshot audits by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_primary_snapshot_audit_report(
    title: str,
    items: list[PrimarySnapshotAudit],
    clock: Clock,
) -> PrimarySnapshotAuditReport:
    groups: dict[str, list[PrimarySnapshotAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimarySnapshotAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return PrimarySnapshotAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_snapshot_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_snapshot_audit_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_primary_snapshot_audit_code(code: str) -> str:
    """Puts a primary snapshot audit code in its canonical PSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSA-"):
        return clean
    return f"PSA-{clean.replace(' ', '-')}"


def summarize_capped_schedule_mappings_for_audit(items: list[CappedScheduleMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_primary_snapshot_audits_from_mapping(items: list[CappedScheduleMapping]) -> list[PrimarySnapshotAudit]:
    out: list[PrimarySnapshotAudit] = []
    for item in items:
        derived = new_primary_snapshot_audit(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_primary_snapshot_audit(item: PrimarySnapshotAudit) -> str:
    return normalize_schedule_adjustment_code(item.code)
