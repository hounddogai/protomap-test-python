"""Adaptive sync run drafts: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.metric.global_throttle_metric import normalize_global_throttle_metric_code
from acme_data.domains.ingestion.throttle.metric.strict_throttle_baseline import StrictThrottleBaseline
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class AdaptiveSyncRunDraftStatus(StrEnum):
    """Where a adaptive sync run draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveSyncRunDraft:
    """A adaptive sync run draft. Its code is unique within a tenant."""

    code: str
    name: str
    title: str
    created_at: int
    quantity: int
    pinned: bool
    capacity: int
    retries: int
    limit: int
    amount: float
    status: AdaptiveSyncRunDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSyncRunDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSyncRunDraftStatus) -> bool:
        match self.status:
            case AdaptiveSyncRunDraftStatus.PROPOSED:
                return next_ == AdaptiveSyncRunDraftStatus.APPROVED or next_ == AdaptiveSyncRunDraftStatus.REJECTED
            case AdaptiveSyncRunDraftStatus.APPROVED:
                match next_:
                    case AdaptiveSyncRunDraftStatus.REJECTED:
                        return True
                return False
            case AdaptiveSyncRunDraftStatus.REJECTED:
                return next_ == AdaptiveSyncRunDraftStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveSyncRunDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive sync run draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.amount + float(self.capacity), 2)

    def copy(self) -> AdaptiveSyncRunDraft:
        return AdaptiveSyncRunDraft(
            code=self.code,
            name=self.name,
            title=self.title,
            created_at=self.created_at,
            quantity=self.quantity,
            pinned=self.pinned,
            capacity=self.capacity,
            retries=self.retries,
            limit=self.limit,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_sync_run_draft(code: str, name: str) -> AdaptiveSyncRunDraft:
    """Starts a adaptive sync run draft in status proposed."""
    return AdaptiveSyncRunDraft(
        code=code,
        name=name,
        title="",
        created_at=0,
        quantity=0,
        pinned=False,
        capacity=0,
        retries=0,
        limit=0,
        amount=0.0,
        status=AdaptiveSyncRunDraftStatus.PROPOSED,
    )


class AdaptiveSyncRunDraftRule(Protocol):
    """A rule a adaptive sync run draft must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSyncRunDraft) -> list[str]: ...


@dataclass
class AdaptiveSyncRunDraftRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveSyncRunDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSyncRunDraftRequiredNameRule:
    message: str

    def check(self, item: AdaptiveSyncRunDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSyncRunDraftQuantityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveSyncRunDraft) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveSyncRunDraftTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveSyncRunDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSyncRunDraftCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveSyncRunDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSyncRunDraftValidator:
    """Runs every rule of a adaptive sync run draft."""

    rules: list[AdaptiveSyncRunDraftRule]

    def validate(self, item: AdaptiveSyncRunDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveSyncRunDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSyncRunDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_sync_run_draft_validator() -> AdaptiveSyncRunDraftValidator:
    return AdaptiveSyncRunDraftValidator(
        rules=[AdaptiveSyncRunDraftRequiredCodeRule(message="adaptive sync run draft needs an entry"), AdaptiveSyncRunDraftRequiredNameRule(message="adaptive sync run draft needs a value"), AdaptiveSyncRunDraftQuantityRangeRule(min=32, max=80), AdaptiveSyncRunDraftTitleLengthRule(max_length=80), AdaptiveSyncRunDraftCodeLengthRule(max_length=120)],
    )


class AdaptiveSyncRunDraftModifier(Protocol):
    """One step of the adaptive sync run draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveSyncRunDraft, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveSyncRunDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveSyncRunDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveSyncRunDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveSyncRunDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveSyncRunDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveSyncRunDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveSyncRunDraftRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: AdaptiveSyncRunDraft, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class MinimumAdaptiveSyncRunDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveSyncRunDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveSyncRunDraftEngine:
    """Runs the adaptive sync run draft steps in order and keeps a trace of each."""

    steps: list[AdaptiveSyncRunDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveSyncRunDraft) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[AdaptiveSyncRunDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_sync_run_draft_engine(flags: Registry) -> AdaptiveSyncRunDraftEngine:
    return AdaptiveSyncRunDraftEngine(
        steps=[FlaggedAdaptiveSyncRunDraftAdjuster(flags=flags, flag="adaptive-sync-run-draft-weighted", percent=-8.0), PercentAdaptiveSyncRunDraftAdjuster(percent=-14.4), CapAdaptiveSyncRunDraftAdjuster(cap=33014.0), AdaptiveSyncRunDraftRetriesOffsetAdjuster(weight=0.44), MinimumAdaptiveSyncRunDraftAdjuster(minimum=35.2)],
        trace=[],
        floor=2.8,
        ceiling=97872.3,
    )


@dataclass
class AdaptiveSyncRunDraftView:
    """How screens and exports show a adaptive sync run draft."""

    code: str
    name: str
    title: str
    created_at: str
    quantity_text: str
    pinned_text: str
    capacity: str
    retries_text: str
    limit_text: str
    amount_text: str
    status_label: str


def to_adaptive_sync_run_draft_view(item: AdaptiveSyncRunDraft) -> AdaptiveSyncRunDraftView:
    return AdaptiveSyncRunDraftView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 64),
        title=item.title,
        created_at=str(item.created_at),
        quantity_text=str(item.quantity),
        pinned_text=f"{item.pinned}",
        capacity=str(item.capacity),
        retries_text=str(item.retries),
        limit_text=str(item.limit),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_sync_run_draft_views(items: list[AdaptiveSyncRunDraft]) -> list[AdaptiveSyncRunDraftView]:
    views: list[AdaptiveSyncRunDraftView] = []
    for item in items:
        views.append(to_adaptive_sync_run_draft_view(item))
    return views


def sum_adaptive_sync_run_draft_view(view: AdaptiveSyncRunDraftView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_quantity = int(view.quantity_text)
    parsed_capacity = int(view.capacity)
    return float(parsed_created_at) + float(parsed_quantity) + float(parsed_capacity)


def adaptive_sync_run_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_sync_run_draft_code(code: str) -> str:
    """Puts a adaptive sync run draft code in its canonical ASRD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASRD-"):
        return clean
    return f"ASRD-{clean.replace(' ', '-')}"


def merge_adaptive_sync_run_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_strict_throttle_baselines_for_draft(items: list[StrictThrottleBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_adaptive_sync_run_drafts_from_baseline(
    items: list[StrictThrottleBaseline],
) -> list[AdaptiveSyncRunDraft]:
    out: list[AdaptiveSyncRunDraft] = []
    for item in items:
        derived = new_adaptive_sync_run_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_adaptive_sync_run_draft(item: AdaptiveSyncRunDraft) -> str:
    return normalize_global_throttle_metric_code(item.code)
