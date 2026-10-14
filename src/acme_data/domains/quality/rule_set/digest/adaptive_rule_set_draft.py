"""Adaptive rule set drafts: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_bundle.manual_quarantine_preference import (
    ManualQuarantinePreference,
    manual_quarantine_preference_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveRuleSetDraftStatus(StrEnum):
    """Where a adaptive rule set draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveRuleSetDraft:
    """One adaptive rule set draft, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    job_id: str
    null_ratio: float
    segment: str
    active: bool
    ceiling: float
    dataset_id: str
    status: AdaptiveRuleSetDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRuleSetDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRuleSetDraftStatus) -> bool:
        match self.status:
            case AdaptiveRuleSetDraftStatus.OPEN:
                match next_:
                    case AdaptiveRuleSetDraftStatus.RESOLVED | AdaptiveRuleSetDraftStatus.REOPENED:
                        return True
                return False
            case AdaptiveRuleSetDraftStatus.IN_REVIEW:
                match next_:
                    case AdaptiveRuleSetDraftStatus.RESOLVED | AdaptiveRuleSetDraftStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveRuleSetDraftStatus.RESOLVED:
                match next_:
                    case AdaptiveRuleSetDraftStatus.REOPENED | AdaptiveRuleSetDraftStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveRuleSetDraftStatus.REOPENED:
                return next_ == AdaptiveRuleSetDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveRuleSetDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive rule set draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(float(self.revision) - self.ceiling, 2)

    def copy(self) -> AdaptiveRuleSetDraft:
        return AdaptiveRuleSetDraft(
            code=self.code,
            label=self.label,
            revision=self.revision,
            job_id=self.job_id,
            null_ratio=self.null_ratio,
            segment=self.segment,
            active=self.active,
            ceiling=self.ceiling,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_rule_set_draft(code: str, label: str) -> AdaptiveRuleSetDraft:
    """Starts a adaptive rule set draft in status open."""
    return AdaptiveRuleSetDraft(
        code=code,
        label=label,
        revision=0,
        job_id="",
        null_ratio=0.0,
        segment="",
        active=False,
        ceiling=0.0,
        dataset_id="",
        status=AdaptiveRuleSetDraftStatus.OPEN,
    )


class AdaptiveRuleSetDraftRule(Protocol):
    """A rule a adaptive rule set draft must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveRuleSetDraft) -> list[str]: ...


@dataclass
class AdaptiveRuleSetDraftActiveGuardRule:
    limit: int

    def check(self, item: AdaptiveRuleSetDraft) -> list[str]:
        if item.active and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while active"]
        return []


@dataclass
class AdaptiveRuleSetDraftCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveRuleSetDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRuleSetDraftAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AdaptiveRuleSetDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class AdaptiveRuleSetDraftRevisionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveRuleSetDraft) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveRuleSetDraftValidator:
    """Runs every rule of a adaptive rule set draft."""

    rules: list[AdaptiveRuleSetDraftRule]

    def validate(self, item: AdaptiveRuleSetDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveRuleSetDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveRuleSetDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_rule_set_draft_validator() -> AdaptiveRuleSetDraftValidator:
    return AdaptiveRuleSetDraftValidator(
        rules=[AdaptiveRuleSetDraftActiveGuardRule(limit=16), AdaptiveRuleSetDraftCodeLengthRule(max_length=3600), AdaptiveRuleSetDraftAllowedLabelRule(allowed=["scheduled"]), AdaptiveRuleSetDraftRevisionRangeRule(min=16, max=255)],
    )


class AdaptiveRuleSetDraftFactor(Protocol):
    """One step of the adaptive rule set draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveRuleSetDraft, value: float) -> float: ...


@dataclass
class CapAdaptiveRuleSetDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveRuleSetDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveRuleSetDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveRuleSetDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveRuleSetDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveRuleSetDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveRuleSetDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveRuleSetDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAdaptiveRuleSetDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveRuleSetDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveRuleSetDraftEngine:
    """Runs the adaptive rule set draft steps in order and keeps a trace of each."""

    steps: list[AdaptiveRuleSetDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveRuleSetDraft) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[AdaptiveRuleSetDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_rule_set_draft_engine(flags: Registry) -> AdaptiveRuleSetDraftEngine:
    return AdaptiveRuleSetDraftEngine(
        steps=[CapAdaptiveRuleSetDraftAdjuster(cap=39387.0), FlaggedAdaptiveRuleSetDraftAdjuster(flags=flags, flag="adaptive-rule-set-draft-manual", percent=-6.3), TieredAdaptiveRuleSetDraftAdjuster(bounds=[1214.0, 4785.0, 9544.0], rates=[0.9, 1.14, 0.99]), RoundingAdaptiveRuleSetDraftAdjuster(step=1.0), MinimumAdaptiveRuleSetDraftAdjuster(minimum=14.8)],
        trace=[],
        floor=2.0,
        ceiling=91565.2,
    )


@dataclass
class AdaptiveRuleSetDraftView:
    """How screens and exports show a adaptive rule set draft."""

    code: str
    label: str
    revision: str
    job_id: str
    null_ratio: str
    segment: str
    active: str
    ceiling: str
    dataset_id: str
    status_label: str


def to_adaptive_rule_set_draft_view(item: AdaptiveRuleSetDraft) -> AdaptiveRuleSetDraftView:
    return AdaptiveRuleSetDraftView(
        code=item.code,
        label=truncate(item.label, 40),
        revision=str(item.revision),
        job_id=item.job_id,
        null_ratio=format(item.null_ratio, ".2f"),
        segment=item.segment,
        active=f"{item.active}",
        ceiling=format(item.ceiling, ".2f"),
        dataset_id=truncate(item.dataset_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_rule_set_draft_views(items: list[AdaptiveRuleSetDraft]) -> list[AdaptiveRuleSetDraftView]:
    views: list[AdaptiveRuleSetDraftView] = []
    for item in items:
        views.append(to_adaptive_rule_set_draft_view(item))
    return views


def sum_adaptive_rule_set_draft_view(view: AdaptiveRuleSetDraftView) -> float:
    parsed_revision = int(view.revision)
    parsed_null_ratio = float(view.null_ratio)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_revision) + parsed_null_ratio + parsed_ceiling


@dataclass
class AdaptiveRuleSetDraftReport:
    """Totals of adaptive rule set drafts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_adaptive_rule_set_draft_report(
    title: str,
    items: list[AdaptiveRuleSetDraft],
    clock: Clock,
) -> AdaptiveRuleSetDraftReport:
    groups: dict[str, list[AdaptiveRuleSetDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveRuleSetDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return AdaptiveRuleSetDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_adaptive_rule_set_draft_code(code: str) -> str:
    """Puts a adaptive rule set draft code in its canonical ARSD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARSD-"):
        return clean
    return f"ARSD-{clean.replace(' ', '-')}"


def probe_adaptive_rule_set_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-rule-set-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_adaptive_rule_set_draft(score: float) -> str:
    """Names the band a adaptive rule set draft score falls in."""
    if score < 56.6:
        return "critical"
    if score < 87.8:
        return "high"
    if score < 96.4:
        return "minimal"
    return "medium"


def adaptive_rule_set_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_manual_quarantine_preferences_for_draft(items: list[ManualQuarantinePreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_adaptive_rule_set_drafts_from_preference(
    items: list[ManualQuarantinePreference],
) -> list[AdaptiveRuleSetDraft]:
    out: list[AdaptiveRuleSetDraft] = []
    for item in items:
        derived = new_adaptive_rule_set_draft(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_adaptive_rule_set_draft(item: AdaptiveRuleSetDraft) -> float:
    return manual_quarantine_preference_weight(6, True)
