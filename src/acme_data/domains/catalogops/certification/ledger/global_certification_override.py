"""Global certification overrides: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_cycle.lenient_glossary_term_ledger import (
    LenientGlossaryTermLedger,
    normalize_lenient_glossary_term_ledger_code,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalCertificationOverrideStatus(StrEnum):
    """Where a global certification override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalCertificationOverride:
    """One global certification override, with what the planners need to act on it."""

    code: str
    name: str
    model_id: str
    column: str
    limit: int
    title: str
    timezone: str
    updated_at: int
    dataset_id: str
    window_days: int
    contact_email: str
    status: GlobalCertificationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCertificationOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalCertificationOverrideStatus) -> bool:
        match self.status:
            case GlobalCertificationOverrideStatus.DRAFT:
                match next_:
                    case GlobalCertificationOverrideStatus.SUSPENDED:
                        return True
                return False
            case GlobalCertificationOverrideStatus.PENDING:
                match next_:
                    case GlobalCertificationOverrideStatus.SUSPENDED | GlobalCertificationOverrideStatus.CLOSED:
                        return True
                return False
            case GlobalCertificationOverrideStatus.ACTIVE:
                return next_ == GlobalCertificationOverrideStatus.SUSPENDED or next_ == GlobalCertificationOverrideStatus.CLOSED
            case GlobalCertificationOverrideStatus.SUSPENDED:
                return next_ == GlobalCertificationOverrideStatus.CLOSED
        return False

    def move_to(self, next_: GlobalCertificationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global certification override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'global certification override'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.window_days) + float(self.limit), 2)

    def copy(self) -> GlobalCertificationOverride:
        return GlobalCertificationOverride(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            column=self.column,
            limit=self.limit,
            title=self.title,
            timezone=self.timezone,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_certification_override(code: str, name: str) -> GlobalCertificationOverride:
    """Starts a global certification override in status draft."""
    return GlobalCertificationOverride(
        code=code,
        name=name,
        model_id="",
        column="",
        limit=0,
        title="",
        timezone="",
        updated_at=0,
        dataset_id="",
        window_days=0,
        contact_email="",
        status=GlobalCertificationOverrideStatus.DRAFT,
    )


class GlobalCertificationOverrideRule(Protocol):
    """A rule a global certification override must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCertificationOverride) -> list[str]: ...


@dataclass
class GlobalCertificationOverrideRequiredModelIdRule:
    message: str

    def check(self, item: GlobalCertificationOverride) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCertificationOverrideUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCertificationOverride) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class GlobalCertificationOverrideAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: GlobalCertificationOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is above maximum"]
        return []


@dataclass
class GlobalCertificationOverrideCodeLengthRule:
    max_length: int

    def check(self, item: GlobalCertificationOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCertificationOverrideValidator:
    """Runs every rule of a global certification override."""

    rules: list[GlobalCertificationOverrideRule]

    def validate(self, item: GlobalCertificationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalCertificationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCertificationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_certification_override_validator() -> GlobalCertificationOverrideValidator:
    return GlobalCertificationOverrideValidator(
        rules=[GlobalCertificationOverrideRequiredModelIdRule(message="global certification override needs an entry"), GlobalCertificationOverrideUpdatedAtRangeRule(min=64, max=80), GlobalCertificationOverrideAllowedModelIdRule(allowed=["batched", "lenient", "capped"]), GlobalCertificationOverrideCodeLengthRule(max_length=1000)],
    )


class GlobalCertificationOverrideAdjuster(Protocol):
    """One step of the global certification override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCertificationOverride, value: float) -> float: ...


@dataclass
class RoundingGlobalCertificationOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCertificationOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumGlobalCertificationOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalCertificationOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameGlobalCertificationOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalCertificationOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalCertificationOverrideUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: GlobalCertificationOverride, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class GlobalCertificationOverrideEngine:
    """Runs the global certification override steps in order and keeps a trace of each."""

    steps: list[GlobalCertificationOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalCertificationOverride) -> float:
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

    def evaluate_all(self, items: list[GlobalCertificationOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_certification_override_engine() -> GlobalCertificationOverrideEngine:
    return GlobalCertificationOverrideEngine(
        steps=[RoundingGlobalCertificationOverrideAdjuster(step=0.25), MinimumGlobalCertificationOverrideAdjuster(minimum=1.3), NameGlobalCertificationOverrideAdjuster(factors={"online": 1.32}), GlobalCertificationOverrideUpdatedAtOffsetAdjuster(weight=0.85)],
        trace=[],
        floor=1.3,
        ceiling=76151.8,
    )


@dataclass
class GlobalCertificationOverrideView:
    """How screens and exports show a global certification override."""

    code: str
    name_text: str
    model_id: str
    column: str
    limit: str
    title_text: str
    timezone_text: str
    updated_at_text: str
    dataset_id: str
    window_days: str
    contact_email: str
    status_label: str


def to_global_certification_override_view(item: GlobalCertificationOverride) -> GlobalCertificationOverrideView:
    return GlobalCertificationOverrideView(
        code=item.code,
        name_text=item.name,
        model_id=item.model_id,
        column=item.column,
        limit=str(item.limit),
        title_text=item.title,
        timezone_text=item.timezone,
        updated_at_text=str(item.updated_at),
        dataset_id=item.dataset_id,
        window_days=str(item.window_days),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_global_certification_override_views(
    items: list[GlobalCertificationOverride],
) -> list[GlobalCertificationOverrideView]:
    views: list[GlobalCertificationOverrideView] = []
    for item in items:
        views.append(to_global_certification_override_view(item))
    return views


def sum_global_certification_override_view(view: GlobalCertificationOverrideView) -> float:
    parsed_limit = int(view.limit)
    parsed_updated_at = int(view.updated_at_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_limit) + float(parsed_updated_at) + float(parsed_window_days)


def global_certification_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def global_certification_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66205.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66205.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_glossary_term_ledgers_for_override(
    items: list[LenientGlossaryTermLedger],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_global_certification_overrides_from_ledger(
    items: list[LenientGlossaryTermLedger],
) -> list[GlobalCertificationOverride]:
    out: list[GlobalCertificationOverride] = []
    for item in items:
        derived = new_global_certification_override(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_global_certification_override(item: GlobalCertificationOverride) -> str:
    return normalize_lenient_glossary_term_ledger_code(item.code)
