"""Manual notebook audits: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.quota.rolling_cell_run_group import rolling_cell_run_group_bucket
from acme_data.domains.notebooks.cell_run.quota.scheduled_cell_run_quota import ScheduledCellRunQuota
from acme_data.domains.notebooks.notebook.entry.notebook_cycle import notebook_cycle_weight
from acme_data.domains.notebooks.notebook.entry.strict_notebook_checkpoint import StrictNotebookCheckpoint
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualNotebookAuditStatus(StrEnum):
    """Where a manual notebook audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualNotebookAudit:
    """A manual notebook audit. Its code is unique within a tenant."""

    code: str
    label: str
    weight: float
    pinned: bool
    revision: int
    floor_value: float
    status: ManualNotebookAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualNotebookAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualNotebookAuditStatus) -> bool:
        match self.status:
            case ManualNotebookAuditStatus.PROPOSED:
                match next_:
                    case ManualNotebookAuditStatus.WITHDRAWN:
                        return True
                return False
            case ManualNotebookAuditStatus.APPROVED:
                return next_ == ManualNotebookAuditStatus.REJECTED
            case ManualNotebookAuditStatus.REJECTED:
                match next_:
                    case ManualNotebookAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualNotebookAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual notebook audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'manual notebook audit'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.floor_value + self.weight, 2)

    def copy(self) -> ManualNotebookAudit:
        return ManualNotebookAudit(
            code=self.code,
            label=self.label,
            weight=self.weight,
            pinned=self.pinned,
            revision=self.revision,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_notebook_audit(code: str, label: str) -> ManualNotebookAudit:
    """Starts a manual notebook audit in status proposed."""
    return ManualNotebookAudit(
        code=code,
        label=label,
        weight=0.0,
        pinned=False,
        revision=0,
        floor_value=0.0,
        status=ManualNotebookAuditStatus.PROPOSED,
    )


class ManualNotebookAuditRule(Protocol):
    """A rule a manual notebook audit must pass. Check returns its problems, or none."""

    def check(self, item: ManualNotebookAudit) -> list[str]: ...


@dataclass
class ManualNotebookAuditFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ManualNotebookAudit) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ManualNotebookAuditRequiredLabelRule:
    message: str

    def check(self, item: ManualNotebookAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualNotebookAuditPinnedGuardRule:
    limit: float

    def check(self, item: ManualNotebookAudit) -> list[str]:
        if item.pinned and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ManualNotebookAuditRequiredCodeRule:
    message: str

    def check(self, item: ManualNotebookAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualNotebookAuditLabelLengthRule:
    max_length: int

    def check(self, item: ManualNotebookAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualNotebookAuditValidator:
    """Runs every rule of a manual notebook audit."""

    rules: list[ManualNotebookAuditRule]

    def validate(self, item: ManualNotebookAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualNotebookAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualNotebookAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_notebook_audit_validator() -> ManualNotebookAuditValidator:
    return ManualNotebookAuditValidator(
        rules=[ManualNotebookAuditFloorValueRangeRule(min=9.5, max=223.8), ManualNotebookAuditRequiredLabelRule(message="manual notebook audit needs a value"), ManualNotebookAuditPinnedGuardRule(limit=4.5), ManualNotebookAuditRequiredCodeRule(message="manual notebook audit needs an entry"), ManualNotebookAuditLabelLengthRule(max_length=16)],
    )


class ManualNotebookAuditAdjuster(Protocol):
    """One step of the manual notebook audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualNotebookAudit, value: float) -> float: ...


@dataclass
class FlaggedManualNotebookAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualNotebookAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualNotebookAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualNotebookAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelManualNotebookAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualNotebookAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentManualNotebookAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualNotebookAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualNotebookAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualNotebookAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualNotebookAuditRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ManualNotebookAudit, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class ManualNotebookAuditEngine:
    """Runs the manual notebook audit steps in order and keeps a trace of each."""

    steps: list[ManualNotebookAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualNotebookAudit) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualNotebookAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_notebook_audit_engine(flags: Registry) -> ManualNotebookAuditEngine:
    return ManualNotebookAuditEngine(
        steps=[FlaggedManualNotebookAuditAdjuster(flags=flags, flag="manual-notebook-audit-lenient", percent=-8.3), MinimumManualNotebookAuditAdjuster(minimum=47.6), LabelManualNotebookAuditAdjuster(factors={"north": 1.05, "online": 0.92}), PercentManualNotebookAuditAdjuster(percent=-2.8), RoundingManualNotebookAuditAdjuster(step=0.1), ManualNotebookAuditRevisionOffsetAdjuster(weight=0.54)],
        trace=[],
        floor=1.3,
        ceiling=89259.3,
    )


@dataclass
class ManualNotebookAuditView:
    """How screens and exports show a manual notebook audit."""

    code_text: str
    label_text: str
    weight_text: str
    pinned_text: str
    revision: str
    floor_value_text: str
    status_label: str


def to_manual_notebook_audit_view(item: ManualNotebookAudit) -> ManualNotebookAuditView:
    return ManualNotebookAuditView(
        code_text=item.code,
        label_text=item.label,
        weight_text=format(item.weight, ".2f"),
        pinned_text=f"{item.pinned}",
        revision=str(item.revision),
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_notebook_audit_views(items: list[ManualNotebookAudit]) -> list[ManualNotebookAuditView]:
    views: list[ManualNotebookAuditView] = []
    for item in items:
        views.append(to_manual_notebook_audit_view(item))
    return views


def sum_manual_notebook_audit_view(view: ManualNotebookAuditView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_revision = int(view.revision)
    parsed_floor_value = float(view.floor_value_text)
    return parsed_weight + float(parsed_revision) + parsed_floor_value


@dataclass
class ManualNotebookAuditReport:
    """Totals of manual notebook audits by label."""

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


def build_manual_notebook_audit_report(
    title: str,
    items: list[ManualNotebookAudit],
    clock: Clock,
) -> ManualNotebookAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ManualNotebookAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_manual_notebook_audit_code(code: str) -> str:
    """Puts a manual notebook audit code in its canonical MNA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MNA-"):
        return clean
    return f"MNA-{clean.replace(' ', '-')}"


def manual_notebook_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def manual_notebook_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_manual_notebook_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-notebook-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_notebook_checkpoints_for_audit(items: list[StrictNotebookCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_manual_notebook_audits_from_checkpoint(
    items: list[StrictNotebookCheckpoint],
) -> list[ManualNotebookAudit]:
    out: list[ManualNotebookAudit] = []
    for item in items:
        derived = new_manual_notebook_audit(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_manual_notebook_audit(item: ManualNotebookAudit) -> float:
    return notebook_cycle_weight(2, True)


def summarize_scheduled_cell_run_quotas_for_audit(items: list[ScheduledCellRunQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_manual_notebook_audits_from_quota(items: list[ScheduledCellRunQuota]) -> list[ManualNotebookAudit]:
    out: list[ManualNotebookAudit] = []
    for item in items:
        derived = new_manual_notebook_audit(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_manual_notebook_audit(item: ManualNotebookAudit) -> str:
    return rolling_cell_run_group_bucket(item.weighted_volume())
