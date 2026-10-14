"""Legacy access request items: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_manifest.strict_access_request_manifest import (
    StrictAccessRequestManifest,
    strict_access_request_manifest_weight,
)
from acme_data.domains.governance.masking_rule.profile.capped_masking_rule_profile import (
    CappedMaskingRuleProfile,
    capped_masking_rule_profile_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyAccessRequestItemStatus(StrEnum):
    """Where a legacy access request item is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyAccessRequestItem:
    """A legacy access request item as the access request team keeps it."""

    code: str
    title: str
    attributes: dict[str, str]
    pinned: bool
    reviewer: str
    summary: str
    capacity: int
    channel: str
    source: str
    status: LegacyAccessRequestItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAccessRequestItemStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyAccessRequestItemStatus) -> bool:
        match self.status:
            case LegacyAccessRequestItemStatus.CREATED:
                match next_:
                    case LegacyAccessRequestItemStatus.VALIDATED | LegacyAccessRequestItemStatus.PUBLISHED:
                        return True
                return False
            case LegacyAccessRequestItemStatus.VALIDATED:
                match next_:
                    case LegacyAccessRequestItemStatus.RETIRED:
                        return True
                return False
            case LegacyAccessRequestItemStatus.PUBLISHED:
                match next_:
                    case LegacyAccessRequestItemStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyAccessRequestItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy access request item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> LegacyAccessRequestItem:
        return LegacyAccessRequestItem(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            pinned=self.pinned,
            reviewer=self.reviewer,
            summary=self.summary,
            capacity=self.capacity,
            channel=self.channel,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_access_request_item(code: str, title: str) -> LegacyAccessRequestItem:
    """Starts a legacy access request item in status created."""
    return LegacyAccessRequestItem(
        code=code,
        title=title,
        attributes={},
        pinned=False,
        reviewer="",
        summary="",
        capacity=0,
        channel="",
        source="",
        status=LegacyAccessRequestItemStatus.CREATED,
    )


class LegacyAccessRequestItemRule(Protocol):
    """A rule a legacy access request item must pass. Check returns its problems, or none."""

    def check(self, item: LegacyAccessRequestItem) -> list[str]: ...


@dataclass
class LegacyAccessRequestItemRequiredTitleRule:
    message: str

    def check(self, item: LegacyAccessRequestItem) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAccessRequestItemCodeLengthRule:
    max_length: int

    def check(self, item: LegacyAccessRequestItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyAccessRequestItemRequiredCodeRule:
    message: str

    def check(self, item: LegacyAccessRequestItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAccessRequestItemSummaryLengthRule:
    max_length: int

    def check(self, item: LegacyAccessRequestItem) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyAccessRequestItemRequiredSummaryRule:
    message: str

    def check(self, item: LegacyAccessRequestItem) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAccessRequestItemValidator:
    """Runs every rule of a legacy access request item."""

    rules: list[LegacyAccessRequestItemRule]

    def validate(self, item: LegacyAccessRequestItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyAccessRequestItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyAccessRequestItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_access_request_item_validator() -> LegacyAccessRequestItemValidator:
    return LegacyAccessRequestItemValidator(
        rules=[LegacyAccessRequestItemRequiredTitleRule(message="legacy access request item needs an entry"), LegacyAccessRequestItemCodeLengthRule(max_length=64), LegacyAccessRequestItemRequiredCodeRule(message="legacy access request item needs this field"), LegacyAccessRequestItemSummaryLengthRule(max_length=64), LegacyAccessRequestItemRequiredSummaryRule(message="legacy access request item needs a value")],
    )


class LegacyAccessRequestItemAdjuster(Protocol):
    """One step of the legacy access request item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyAccessRequestItem, value: float) -> float: ...


@dataclass
class LegacyAccessRequestItemCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: LegacyAccessRequestItem, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class TieredLegacyAccessRequestItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyAccessRequestItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyAccessRequestItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyAccessRequestItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyAccessRequestItemEngine:
    """Runs the legacy access request item steps in order and keeps a trace of each."""

    steps: list[LegacyAccessRequestItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyAccessRequestItem) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyAccessRequestItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_access_request_item_engine(flags: Registry) -> LegacyAccessRequestItemEngine:
    return LegacyAccessRequestItemEngine(
        steps=[LegacyAccessRequestItemCapacityOffsetAdjuster(weight=0.02), TieredLegacyAccessRequestItemAdjuster(bounds=[7082.0, 9427.0, 9617.0], rates=[1.17, 1.1, 0.82]), FlaggedLegacyAccessRequestItemAdjuster(flags=flags, flag="legacy-access-request-item-seasonal", percent=-2.5)],
        trace=[],
        floor=1.8,
        ceiling=55245.5,
    )


@dataclass
class LegacyAccessRequestItemView:
    """How screens and exports show a legacy access request item."""

    code_text: str
    title_text: str
    pinned_text: str
    reviewer: str
    summary: str
    capacity: str
    channel: str
    source: str
    status_label: str


def to_legacy_access_request_item_view(item: LegacyAccessRequestItem) -> LegacyAccessRequestItemView:
    return LegacyAccessRequestItemView(
        code_text=item.code,
        title_text=item.title,
        pinned_text=f"{item.pinned}",
        reviewer=truncate(item.reviewer, 80),
        summary=item.summary,
        capacity=str(item.capacity),
        channel=truncate(item.channel, 40),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_access_request_item_views(items: list[LegacyAccessRequestItem]) -> list[LegacyAccessRequestItemView]:
    views: list[LegacyAccessRequestItemView] = []
    for item in items:
        views.append(to_legacy_access_request_item_view(item))
    return views


def sum_legacy_access_request_item_view(view: LegacyAccessRequestItemView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


@dataclass
class LegacyAccessRequestItemReport:
    """Totals of legacy access request items by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_legacy_access_request_item_report(
    title: str,
    items: list[LegacyAccessRequestItem],
    clock: Clock,
) -> LegacyAccessRequestItemReport:
    groups: dict[str, list[LegacyAccessRequestItem]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyAccessRequestItem] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LegacyAccessRequestItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_legacy_access_request_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_access_request_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-access-request-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_access_request_manifests_for_item(
    items: list[StrictAccessRequestManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_legacy_access_request_items_from_manifest(
    items: list[StrictAccessRequestManifest],
) -> list[LegacyAccessRequestItem]:
    out: list[LegacyAccessRequestItem] = []
    for item in items:
        derived = new_legacy_access_request_item(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_legacy_access_request_item(item: LegacyAccessRequestItem) -> float:
    return strict_access_request_manifest_weight(1, True)


def summarize_capped_masking_rule_profiles_for_item(items: list[CappedMaskingRuleProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_legacy_access_request_items_from_profile(
    items: list[CappedMaskingRuleProfile],
) -> list[LegacyAccessRequestItem]:
    out: list[LegacyAccessRequestItem] = []
    for item in items:
        derived = new_legacy_access_request_item(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_legacy_access_request_item_extra(item: LegacyAccessRequestItem) -> float:
    return capped_masking_rule_profile_weight(6, True)
