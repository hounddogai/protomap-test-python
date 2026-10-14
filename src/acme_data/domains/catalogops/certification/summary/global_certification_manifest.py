"""Global certification manifests: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.default_policy_window.primary_tag_policy_milestone import (
    PrimaryTagPolicyMilestone,
    primary_tag_policy_milestone_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalCertificationManifestStatus(StrEnum):
    """Where a global certification manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalCertificationManifest:
    """A global certification manifest. Its code is unique within a tenant."""

    code: str
    name: str
    null_ratio: float
    approved: bool
    dataset_id: str
    window_days: int
    status: GlobalCertificationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCertificationManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalCertificationManifestStatus) -> bool:
        match self.status:
            case GlobalCertificationManifestStatus.NEW:
                match next_:
                    case GlobalCertificationManifestStatus.RUNNING:
                        return True
                return False
            case GlobalCertificationManifestStatus.QUEUED:
                match next_:
                    case GlobalCertificationManifestStatus.FAILED:
                        return True
                return False
            case GlobalCertificationManifestStatus.RUNNING:
                match next_:
                    case GlobalCertificationManifestStatus.DONE:
                        return True
                return False
            case GlobalCertificationManifestStatus.DONE:
                return next_ == GlobalCertificationManifestStatus.FAILED
        return False

    def move_to(self, next_: GlobalCertificationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global certification manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global certification manifest'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.window_days) - self.null_ratio, 2)

    def copy(self) -> GlobalCertificationManifest:
        return GlobalCertificationManifest(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            approved=self.approved,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_certification_manifest(code: str, name: str) -> GlobalCertificationManifest:
    """Starts a global certification manifest in status new."""
    return GlobalCertificationManifest(
        code=code,
        name=name,
        null_ratio=0.0,
        approved=False,
        dataset_id="",
        window_days=0,
        status=GlobalCertificationManifestStatus.NEW,
    )


class GlobalCertificationManifestRule(Protocol):
    """A rule a global certification manifest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCertificationManifest) -> list[str]: ...


@dataclass
class GlobalCertificationManifestWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCertificationManifest) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class GlobalCertificationManifestCodePrefixRule:
    prefix: str

    def check(self, item: GlobalCertificationManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalCertificationManifestCodeLengthRule:
    max_length: int

    def check(self, item: GlobalCertificationManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCertificationManifestDatasetIdLengthRule:
    max_length: int

    def check(self, item: GlobalCertificationManifest) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCertificationManifestValidator:
    """Runs every rule of a global certification manifest."""

    rules: list[GlobalCertificationManifestRule]

    def validate(self, item: GlobalCertificationManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalCertificationManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCertificationManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_certification_manifest_validator() -> GlobalCertificationManifestValidator:
    return GlobalCertificationManifestValidator(
        rules=[GlobalCertificationManifestWindowDaysRangeRule(min=64, max=80), GlobalCertificationManifestCodePrefixRule(prefix="OPS"), GlobalCertificationManifestCodeLengthRule(max_length=32), GlobalCertificationManifestDatasetIdLengthRule(max_length=3600)],
    )


@dataclass
class GlobalCertificationManifestView:
    """How screens and exports show a global certification manifest."""

    code: str
    name: str
    null_ratio: str
    approved: str
    dataset_id: str
    window_days: str
    status_label: str


def to_global_certification_manifest_view(item: GlobalCertificationManifest) -> GlobalCertificationManifestView:
    return GlobalCertificationManifestView(
        code=item.code,
        name=truncate(item.name, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        approved=f"{item.approved}",
        dataset_id=truncate(item.dataset_id, 80),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_global_certification_manifest_views(
    items: list[GlobalCertificationManifest],
) -> list[GlobalCertificationManifestView]:
    views: list[GlobalCertificationManifestView] = []
    for item in items:
        views.append(to_global_certification_manifest_view(item))
    return views


def sum_global_certification_manifest_view(view: GlobalCertificationManifestView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_window_days = int(view.window_days)
    return parsed_null_ratio + float(parsed_window_days)


@dataclass
class GlobalCertificationManifestReport:
    """Totals of global certification manifests by name."""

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


def build_global_certification_manifest_report(
    title: str,
    items: list[GlobalCertificationManifest],
    clock: Clock,
) -> GlobalCertificationManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalCertificationManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_global_certification_manifest_code(code: str) -> str:
    """Puts a global certification manifest code in its canonical GCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCM-"):
        return clean
    return f"GCM-{clean.replace(' ', '-')}"


def probe_global_certification_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-certification-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_certification_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_certification_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6328.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6328.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_tag_policy_milestones_for_manifest(
    items: list[PrimaryTagPolicyMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_global_certification_manifests_from_milestone(
    items: list[PrimaryTagPolicyMilestone],
) -> list[GlobalCertificationManifest]:
    out: list[GlobalCertificationManifest] = []
    for item in items:
        derived = new_global_certification_manifest(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_global_certification_manifest(item: GlobalCertificationManifest) -> float:
    return primary_tag_policy_milestone_weight(9, True)
