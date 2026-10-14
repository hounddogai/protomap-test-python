"""Global connector drafts: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.audit.default_sync_run_audit import normalize_default_sync_run_audit_code
from acme_data.domains.ingestion.sync_run.audit.rolling_sync_run_ledger import RollingSyncRunLedger
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalConnectorDraftStatus(StrEnum):
    """Where a global connector draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalConnectorDraft:
    """One global connector draft, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    tags: list[str]
    quantity: int
    pinned: bool
    watermark: int
    description: str
    status: GlobalConnectorDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalConnectorDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalConnectorDraftStatus) -> bool:
        match self.status:
            case GlobalConnectorDraftStatus.PLANNED:
                match next_:
                    case GlobalConnectorDraftStatus.SCHEDULED | GlobalConnectorDraftStatus.IN_PROGRESS:
                        return True
                return False
            case GlobalConnectorDraftStatus.SCHEDULED:
                match next_:
                    case GlobalConnectorDraftStatus.IN_PROGRESS | GlobalConnectorDraftStatus.CANCELLED:
                        return True
                return False
            case GlobalConnectorDraftStatus.IN_PROGRESS:
                return next_ == GlobalConnectorDraftStatus.COMPLETED or next_ == GlobalConnectorDraftStatus.CANCELLED
            case GlobalConnectorDraftStatus.COMPLETED:
                match next_:
                    case GlobalConnectorDraftStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalConnectorDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global connector draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.quantity) * float(self.watermark), 2)

    def copy(self) -> GlobalConnectorDraft:
        return GlobalConnectorDraft(
            code=self.code,
            label=self.label,
            channel=self.channel,
            tags=self.tags,
            quantity=self.quantity,
            pinned=self.pinned,
            watermark=self.watermark,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_connector_draft(code: str, label: str) -> GlobalConnectorDraft:
    """Starts a global connector draft in status planned."""
    return GlobalConnectorDraft(
        code=code,
        label=label,
        channel="",
        tags=[],
        quantity=0,
        pinned=False,
        watermark=0,
        description="",
        status=GlobalConnectorDraftStatus.PLANNED,
    )


class GlobalConnectorDraftRule(Protocol):
    """A rule a global connector draft must pass. Check returns its problems, or none."""

    def check(self, item: GlobalConnectorDraft) -> list[str]: ...


@dataclass
class GlobalConnectorDraftRequiredLabelRule:
    message: str

    def check(self, item: GlobalConnectorDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalConnectorDraftDescriptionLengthRule:
    max_length: int

    def check(self, item: GlobalConnectorDraft) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalConnectorDraftQuantityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalConnectorDraft) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class GlobalConnectorDraftValidator:
    """Runs every rule of a global connector draft."""

    rules: list[GlobalConnectorDraftRule]

    def validate(self, item: GlobalConnectorDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalConnectorDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalConnectorDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_connector_draft_validator() -> GlobalConnectorDraftValidator:
    return GlobalConnectorDraftValidator(
        rules=[GlobalConnectorDraftRequiredLabelRule(message="global connector draft needs an entry"), GlobalConnectorDraftDescriptionLengthRule(max_length=255), GlobalConnectorDraftQuantityRangeRule(min=16, max=255)],
    )


class GlobalConnectorDraftAdjuster(Protocol):
    """One step of the global connector draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalConnectorDraft, value: float) -> float: ...


@dataclass
class FlaggedGlobalConnectorDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalConnectorDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalConnectorDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalConnectorDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalConnectorDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalConnectorDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalConnectorDraftEngine:
    """Runs the global connector draft steps in order and keeps a trace of each."""

    steps: list[GlobalConnectorDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalConnectorDraft) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalConnectorDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_connector_draft_engine(flags: Registry) -> GlobalConnectorDraftEngine:
    return GlobalConnectorDraftEngine(
        steps=[FlaggedGlobalConnectorDraftAdjuster(flags=flags, flag="global-connector-draft-regional", percent=-5.7), MinimumGlobalConnectorDraftAdjuster(minimum=49.8), CapGlobalConnectorDraftAdjuster(cap=39925.0)],
        trace=[],
        floor=4.5,
        ceiling=76882.3,
    )


@dataclass
class GlobalConnectorDraftView:
    """How screens and exports show a global connector draft."""

    code_text: str
    label: str
    channel: str
    quantity: str
    pinned: str
    watermark: str
    description: str
    status_label: str


def to_global_connector_draft_view(item: GlobalConnectorDraft) -> GlobalConnectorDraftView:
    return GlobalConnectorDraftView(
        code_text=truncate(item.code, 120),
        label=item.label,
        channel=item.channel,
        quantity=str(item.quantity),
        pinned=f"{item.pinned}",
        watermark=str(item.watermark),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_global_connector_draft_views(items: list[GlobalConnectorDraft]) -> list[GlobalConnectorDraftView]:
    views: list[GlobalConnectorDraftView] = []
    for item in items:
        views.append(to_global_connector_draft_view(item))
    return views


def sum_global_connector_draft_view(view: GlobalConnectorDraftView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_watermark = int(view.watermark)
    return float(parsed_quantity) + float(parsed_watermark)


def probe_global_connector_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-connector-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_global_connector_draft(score: float) -> str:
    """Names the band a global connector draft score falls in."""
    if score < 44.1:
        return "high"
    if score < 62.5:
        return "elevated"
    if score < 68.3:
        return "low"
    return "critical"


def normalize_global_connector_draft_code(code: str) -> str:
    """Puts a global connector draft code in its canonical GCD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCD-"):
        return clean
    return f"GCD-{clean.replace(' ', '-')}"


def summarize_rolling_sync_run_ledgers_for_draft(items: list[RollingSyncRunLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_global_connector_drafts_from_ledger(items: list[RollingSyncRunLedger]) -> list[GlobalConnectorDraft]:
    out: list[GlobalConnectorDraft] = []
    for item in items:
        derived = new_global_connector_draft(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_global_connector_draft(item: GlobalConnectorDraft) -> str:
    return normalize_default_sync_run_audit_code(item.code)
