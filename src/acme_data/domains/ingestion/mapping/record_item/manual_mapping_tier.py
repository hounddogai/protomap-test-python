"""Manual mapping tiers: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.entry.mapping_rule import MappingRule, normalize_mapping_rule_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualMappingTierStatus(StrEnum):
    """Where a manual mapping tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualMappingTier:
    """One manual mapping tier, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    active: bool
    expires_at: int
    dataset_id: str
    owner_team: str
    notes: str
    status: ManualMappingTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMappingTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualMappingTierStatus) -> bool:
        match self.status:
            case ManualMappingTierStatus.OPEN:
                return next_ == ManualMappingTierStatus.ARCHIVED
            case ManualMappingTierStatus.IN_REVIEW:
                match next_:
                    case ManualMappingTierStatus.ARCHIVED:
                        return True
                return False
            case ManualMappingTierStatus.RESOLVED:
                return next_ == ManualMappingTierStatus.REOPENED or next_ == ManualMappingTierStatus.ARCHIVED
            case ManualMappingTierStatus.REOPENED:
                match next_:
                    case ManualMappingTierStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualMappingTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual mapping tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'manual mapping tier'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.revision) + float(self.expires_at), 2)

    def copy(self) -> ManualMappingTier:
        return ManualMappingTier(
            code=self.code,
            label=self.label,
            revision=self.revision,
            active=self.active,
            expires_at=self.expires_at,
            dataset_id=self.dataset_id,
            owner_team=self.owner_team,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_mapping_tier(code: str, label: str) -> ManualMappingTier:
    """Starts a manual mapping tier in status open."""
    return ManualMappingTier(
        code=code,
        label=label,
        revision=0,
        active=False,
        expires_at=0,
        dataset_id="",
        owner_team="",
        notes="",
        status=ManualMappingTierStatus.OPEN,
    )


class ManualMappingTierRule(Protocol):
    """A rule a manual mapping tier must pass. Check returns its problems, or none."""

    def check(self, item: ManualMappingTier) -> list[str]: ...


@dataclass
class ManualMappingTierRequiredOwnerTeamRule:
    message: str

    def check(self, item: ManualMappingTier) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualMappingTierActiveGuardRule:
    limit: int

    def check(self, item: ManualMappingTier) -> list[str]:
        if item.active and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while active"]
        return []


@dataclass
class ManualMappingTierAllowedNotesRule:
    allowed: list[str]

    def check(self, item: ManualMappingTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is blocked"]
        return []


@dataclass
class ManualMappingTierDatasetIdLengthRule:
    max_length: int

    def check(self, item: ManualMappingTier) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMappingTierCodeLengthRule:
    max_length: int

    def check(self, item: ManualMappingTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMappingTierValidator:
    """Runs every rule of a manual mapping tier."""

    rules: list[ManualMappingTierRule]

    def validate(self, item: ManualMappingTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualMappingTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualMappingTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_mapping_tier_validator() -> ManualMappingTierValidator:
    return ManualMappingTierValidator(
        rules=[ManualMappingTierRequiredOwnerTeamRule(message="manual mapping tier needs an entry"), ManualMappingTierActiveGuardRule(limit=32), ManualMappingTierAllowedNotesRule(allowed=[]), ManualMappingTierDatasetIdLengthRule(max_length=16), ManualMappingTierCodeLengthRule(max_length=120)],
    )


@dataclass
class ManualMappingTierView:
    """How screens and exports show a manual mapping tier."""

    code_text: str
    label: str
    revision_text: str
    active: str
    expires_at: str
    dataset_id: str
    owner_team_text: str
    notes: str
    status_label: str


def to_manual_mapping_tier_view(item: ManualMappingTier) -> ManualMappingTierView:
    return ManualMappingTierView(
        code_text=truncate(item.code, 64),
        label=truncate(item.label, 120),
        revision_text=str(item.revision),
        active=f"{item.active}",
        expires_at=str(item.expires_at),
        dataset_id=item.dataset_id,
        owner_team_text=truncate(item.owner_team, 120),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_manual_mapping_tier_views(items: list[ManualMappingTier]) -> list[ManualMappingTierView]:
    views: list[ManualMappingTierView] = []
    for item in items:
        views.append(to_manual_mapping_tier_view(item))
    return views


def sum_manual_mapping_tier_view(view: ManualMappingTierView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_revision) + float(parsed_expires_at)


@dataclass
class ManualMappingTierReport:
    """Totals of manual mapping tiers by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_manual_mapping_tier_report(
    title: str,
    items: list[ManualMappingTier],
    clock: Clock,
) -> ManualMappingTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualMappingTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_manual_mapping_tier_code(code: str) -> str:
    """Puts a manual mapping tier code in its canonical MMT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MMT-"):
        return clean
    return f"MMT-{clean.replace(' ', '-')}"


def classify_manual_mapping_tier(score: float) -> str:
    """Names the band a manual mapping tier score falls in."""
    if score < 12.2:
        return "ok"
    if score < 14.6:
        return "low"
    return "medium"


def manual_mapping_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_manual_mapping_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_mapping_rules_for_tier(items: list[MappingRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_manual_mapping_tiers_from_rule(items: list[MappingRule]) -> list[ManualMappingTier]:
    out: list[ManualMappingTier] = []
    for item in items:
        derived = new_manual_mapping_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_manual_mapping_tier(item: ManualMappingTier) -> str:
    return normalize_mapping_rule_code(item.code)
