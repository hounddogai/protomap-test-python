"""Cursor templates: the record, its validation rules, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.milestone.sync_run_draft import SyncRunDraft
from acme_data.domains.ingestion.sync_run.milestone.sync_run_milestone import normalize_sync_run_milestone_code
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CursorTemplateStatus(StrEnum):
    """Where a cursor template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CursorTemplate:
    """A cursor template as the cursor team keeps it."""

    code: str
    name: str
    null_ratio: float
    locale: str
    version: int
    drift: float
    status: CursorTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CursorTemplateStatus) -> bool:
        match self.status:
            case CursorTemplateStatus.REQUESTED:
                match next_:
                    case CursorTemplateStatus.REVOKED | CursorTemplateStatus.EXPIRED:
                        return True
                return False
            case CursorTemplateStatus.GRANTED:
                match next_:
                    case CursorTemplateStatus.REVOKED | CursorTemplateStatus.EXPIRED:
                        return True
                return False
            case CursorTemplateStatus.REVOKED:
                match next_:
                    case CursorTemplateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(self.drift + float(self.version), 2)

    def copy(self) -> CursorTemplate:
        return CursorTemplate(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            locale=self.locale,
            version=self.version,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_cursor_template(code: str, name: str) -> CursorTemplate:
    """Starts a cursor template in status requested."""
    return CursorTemplate(
        code=code,
        name=name,
        null_ratio=0.0,
        locale="",
        version=0,
        drift=0.0,
        status=CursorTemplateStatus.REQUESTED,
    )


class CursorTemplateRule(Protocol):
    """A rule a cursor template must pass. Check returns its problems, or none."""

    def check(self, item: CursorTemplate) -> list[str]: ...


@dataclass
class CursorTemplateDriftRangeRule:
    min: float
    max: float

    def check(self, item: CursorTemplate) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class CursorTemplateAllowedNameRule:
    allowed: list[str]

    def check(self, item: CursorTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class CursorTemplateCodePrefixRule:
    prefix: str

    def check(self, item: CursorTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorTemplateRequiredCodeRule:
    message: str

    def check(self, item: CursorTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorTemplateValidator:
    """Runs every rule of a cursor template."""

    rules: list[CursorTemplateRule]

    def validate(self, item: CursorTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_template_validator() -> CursorTemplateValidator:
    return CursorTemplateValidator(
        rules=[CursorTemplateDriftRangeRule(min=4.4, max=2212.6), CursorTemplateAllowedNameRule(allowed=["capped", "default"]), CursorTemplateCodePrefixRule(prefix="OPS"), CursorTemplateRequiredCodeRule(message="cursor template needs a value")],
    )


class CursorTemplateAdjuster(Protocol):
    """One step of the cursor template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorTemplate, value: float) -> float: ...


@dataclass
class MinimumCursorTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCursorTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCursorTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCursorTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCursorTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorTemplateEngine:
    """Runs the cursor template steps in order and keeps a trace of each."""

    steps: list[CursorTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CursorTemplate) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[CursorTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cursor_template_engine(flags: Registry) -> CursorTemplateEngine:
    return CursorTemplateEngine(
        steps=[MinimumCursorTemplateAdjuster(minimum=45.7), TieredCursorTemplateAdjuster(bounds=[1544.0, 9526.0], rates=[0.89, 0.83]), PercentCursorTemplateAdjuster(percent=-4.0), CapCursorTemplateAdjuster(cap=31497.0), FlaggedCursorTemplateAdjuster(flags=flags, flag="cursor-template-adaptive", percent=-0.8)],
        trace=[],
        floor=4.1,
        ceiling=57860.5,
    )


def cursor_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def cursor_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_sync_run_drafts_for_template(items: list[SyncRunDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_cursor_templates_from_draft(items: list[SyncRunDraft]) -> list[CursorTemplate]:
    out: list[CursorTemplate] = []
    for item in items:
        derived = new_cursor_template(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def resolve_cursor_template(item: CursorTemplate) -> str:
    return normalize_sync_run_milestone_code(item.code)
