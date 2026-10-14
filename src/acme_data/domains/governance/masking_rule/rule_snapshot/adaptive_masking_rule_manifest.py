"""Adaptive masking rule manifests: the record, its validation rules, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.default_audit_manifest.capped_audit_manifest import (
    normalize_capped_audit_manifest_code,
)
from acme_data.domains.governance.audit.default_audit_manifest.manual_audit_policy import ManualAuditPolicy
from acme_data.domains.governance.purpose.purpose_agreement.manual_purpose_slot import (
    ManualPurposeSlot,
    normalize_manual_purpose_slot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveMaskingRuleManifestStatus(StrEnum):
    """Where a adaptive masking rule manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveMaskingRuleManifest:
    """The record of a adaptive masking rule manifest and its current status."""

    code: str
    name: str
    maximum: float
    batch_size: int
    attempts: int
    threshold: float
    retries: int
    status: AdaptiveMaskingRuleManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMaskingRuleManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMaskingRuleManifestStatus) -> bool:
        match self.status:
            case AdaptiveMaskingRuleManifestStatus.OPEN:
                match next_:
                    case AdaptiveMaskingRuleManifestStatus.IN_REVIEW | AdaptiveMaskingRuleManifestStatus.REOPENED:
                        return True
                return False
            case AdaptiveMaskingRuleManifestStatus.IN_REVIEW:
                match next_:
                    case AdaptiveMaskingRuleManifestStatus.REOPENED | AdaptiveMaskingRuleManifestStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveMaskingRuleManifestStatus.RESOLVED:
                return next_ == AdaptiveMaskingRuleManifestStatus.REOPENED or next_ == AdaptiveMaskingRuleManifestStatus.ARCHIVED
            case AdaptiveMaskingRuleManifestStatus.REOPENED:
                match next_:
                    case AdaptiveMaskingRuleManifestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveMaskingRuleManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive masking rule manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_load(self) -> float:
        return round(self.threshold + float(self.batch_size), 2)

    def copy(self) -> AdaptiveMaskingRuleManifest:
        return AdaptiveMaskingRuleManifest(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            batch_size=self.batch_size,
            attempts=self.attempts,
            threshold=self.threshold,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_masking_rule_manifest(code: str, name: str) -> AdaptiveMaskingRuleManifest:
    """Starts a adaptive masking rule manifest in status open."""
    return AdaptiveMaskingRuleManifest(
        code=code,
        name=name,
        maximum=0.0,
        batch_size=0,
        attempts=0,
        threshold=0.0,
        retries=0,
        status=AdaptiveMaskingRuleManifestStatus.OPEN,
    )


class AdaptiveMaskingRuleManifestRule(Protocol):
    """A rule a adaptive masking rule manifest must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveMaskingRuleManifest) -> list[str]: ...


@dataclass
class AdaptiveMaskingRuleManifestRequiredNameRule:
    message: str

    def check(self, item: AdaptiveMaskingRuleManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveMaskingRuleManifestNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveMaskingRuleManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMaskingRuleManifestBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveMaskingRuleManifest) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveMaskingRuleManifestCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveMaskingRuleManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMaskingRuleManifestMaximumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveMaskingRuleManifest) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveMaskingRuleManifestValidator:
    """Runs every rule of a adaptive masking rule manifest."""

    rules: list[AdaptiveMaskingRuleManifestRule]

    def validate(self, item: AdaptiveMaskingRuleManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveMaskingRuleManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveMaskingRuleManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_masking_rule_manifest_validator() -> AdaptiveMaskingRuleManifestValidator:
    return AdaptiveMaskingRuleManifestValidator(
        rules=[AdaptiveMaskingRuleManifestRequiredNameRule(message="adaptive masking rule manifest needs this field"), AdaptiveMaskingRuleManifestNameLengthRule(max_length=1000), AdaptiveMaskingRuleManifestBatchSizeRangeRule(min=16, max=80), AdaptiveMaskingRuleManifestCodeLengthRule(max_length=1000), AdaptiveMaskingRuleManifestMaximumRangeRule(min=1.8, max=2318.4)],
    )


class AdaptiveMaskingRuleManifestFactor(Protocol):
    """One step of the adaptive masking rule manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveMaskingRuleManifest, value: float) -> float: ...


@dataclass
class PercentAdaptiveMaskingRuleManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveMaskingRuleManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveMaskingRuleManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveMaskingRuleManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameAdaptiveMaskingRuleManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveMaskingRuleManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAdaptiveMaskingRuleManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveMaskingRuleManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveMaskingRuleManifestEngine:
    """Runs the adaptive masking rule manifest steps in order and keeps a trace of each."""

    steps: list[AdaptiveMaskingRuleManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveMaskingRuleManifest) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveMaskingRuleManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_masking_rule_manifest_engine() -> AdaptiveMaskingRuleManifestEngine:
    return AdaptiveMaskingRuleManifestEngine(
        steps=[PercentAdaptiveMaskingRuleManifestAdjuster(percent=-5.2), MinimumAdaptiveMaskingRuleManifestAdjuster(minimum=30.1), NameAdaptiveMaskingRuleManifestAdjuster(factors={"retail": 0.94, "west": 1.16, "east": 1.33}), TieredAdaptiveMaskingRuleManifestAdjuster(bounds=[1042.0, 8897.0], rates=[1.19, 0.95])],
        trace=[],
        floor=4.8,
        ceiling=36782.9,
    )


@dataclass
class AdaptiveMaskingRuleManifestView:
    """How screens and exports show a adaptive masking rule manifest."""

    code: str
    name: str
    maximum: str
    batch_size: str
    attempts_text: str
    threshold: str
    retries: str
    status_label: str


def to_adaptive_masking_rule_manifest_view(item: AdaptiveMaskingRuleManifest) -> AdaptiveMaskingRuleManifestView:
    return AdaptiveMaskingRuleManifestView(
        code=item.code,
        name=truncate(item.name, 40),
        maximum=format(item.maximum, ".2f"),
        batch_size=str(item.batch_size),
        attempts_text=str(item.attempts),
        threshold=format(item.threshold, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_masking_rule_manifest_views(
    items: list[AdaptiveMaskingRuleManifest],
) -> list[AdaptiveMaskingRuleManifestView]:
    views: list[AdaptiveMaskingRuleManifestView] = []
    for item in items:
        views.append(to_adaptive_masking_rule_manifest_view(item))
    return views


def sum_adaptive_masking_rule_manifest_view(view: AdaptiveMaskingRuleManifestView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_batch_size = int(view.batch_size)
    parsed_attempts = int(view.attempts_text)
    return parsed_maximum + float(parsed_batch_size) + float(parsed_attempts)


@dataclass
class AdaptiveMaskingRuleManifestReport:
    """Totals of adaptive masking rule manifests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_adaptive_masking_rule_manifest_report(
    title: str,
    items: list[AdaptiveMaskingRuleManifest],
    clock: Clock,
) -> AdaptiveMaskingRuleManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveMaskingRuleManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_masking_rule_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def adaptive_masking_rule_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_manual_audit_policies_for_manifest(items: list[ManualAuditPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_masking_rule_manifests_from_policy(
    items: list[ManualAuditPolicy],
) -> list[AdaptiveMaskingRuleManifest]:
    out: list[AdaptiveMaskingRuleManifest] = []
    for item in items:
        derived = new_adaptive_masking_rule_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_adaptive_masking_rule_manifest(item: AdaptiveMaskingRuleManifest) -> str:
    return normalize_capped_audit_manifest_code(item.code)


def summarize_manual_purpose_slots_for_manifest(items: list[ManualPurposeSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_adaptive_masking_rule_manifests_from_slot(
    items: list[ManualPurposeSlot],
) -> list[AdaptiveMaskingRuleManifest]:
    out: list[AdaptiveMaskingRuleManifest] = []
    for item in items:
        derived = new_adaptive_masking_rule_manifest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_adaptive_masking_rule_manifest(item: AdaptiveMaskingRuleManifest) -> str:
    return normalize_manual_purpose_slot_code(item.code)
