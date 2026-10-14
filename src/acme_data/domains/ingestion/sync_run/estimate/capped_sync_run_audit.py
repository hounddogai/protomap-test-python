"""Capped sync run audits: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class CappedSyncRunAuditStatus(StrEnum):
    """Where a capped sync run audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedSyncRunAudit:
    """A capped sync run audit as the sync run team keeps it."""

    code: str
    name: str
    unit: str
    title: str
    dataset_id: str
    owner_id: str
    active: bool
    margin: float
    retries: int
    contact_email: str
    status: CappedSyncRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedSyncRunAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedSyncRunAuditStatus) -> bool:
        match self.status:
            case CappedSyncRunAuditStatus.REQUESTED:
                return next_ == CappedSyncRunAuditStatus.REVOKED or next_ == CappedSyncRunAuditStatus.EXPIRED
            case CappedSyncRunAuditStatus.GRANTED:
                match next_:
                    case CappedSyncRunAuditStatus.REVOKED | CappedSyncRunAuditStatus.EXPIRED:
                        return True
                return False
            case CappedSyncRunAuditStatus.REVOKED:
                match next_:
                    case CappedSyncRunAuditStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedSyncRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped sync run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped sync run audit'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.retries) * self.margin, 2)

    def copy(self) -> CappedSyncRunAudit:
        return CappedSyncRunAudit(
            code=self.code,
            name=self.name,
            unit=self.unit,
            title=self.title,
            dataset_id=self.dataset_id,
            owner_id=self.owner_id,
            active=self.active,
            margin=self.margin,
            retries=self.retries,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_sync_run_audit(code: str, name: str) -> CappedSyncRunAudit:
    """Starts a capped sync run audit in status requested."""
    return CappedSyncRunAudit(
        code=code,
        name=name,
        unit="",
        title="",
        dataset_id="",
        owner_id="",
        active=False,
        margin=0.0,
        retries=0,
        contact_email="",
        status=CappedSyncRunAuditStatus.REQUESTED,
    )


class CappedSyncRunAuditRule(Protocol):
    """A rule a capped sync run audit must pass. Check returns its problems, or none."""

    def check(self, item: CappedSyncRunAudit) -> list[str]: ...


@dataclass
class CappedSyncRunAuditRetriesRangeRule:
    min: int
    max: int

    def check(self, item: CappedSyncRunAudit) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class CappedSyncRunAuditNameLengthRule:
    max_length: int

    def check(self, item: CappedSyncRunAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSyncRunAuditRequiredUnitRule:
    message: str

    def check(self, item: CappedSyncRunAudit) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedSyncRunAuditActiveGuardRule:
    limit: float

    def check(self, item: CappedSyncRunAudit) -> list[str]:
        if item.active and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while active"]
        return []


@dataclass
class CappedSyncRunAuditRequiredNameRule:
    message: str

    def check(self, item: CappedSyncRunAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedSyncRunAuditMarginRangeRule:
    min: float
    max: float

    def check(self, item: CappedSyncRunAudit) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class CappedSyncRunAuditValidator:
    """Runs every rule of a capped sync run audit."""

    rules: list[CappedSyncRunAuditRule]

    def validate(self, item: CappedSyncRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedSyncRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedSyncRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_sync_run_audit_validator() -> CappedSyncRunAuditValidator:
    return CappedSyncRunAuditValidator(
        rules=[CappedSyncRunAuditRetriesRangeRule(min=16, max=1000), CappedSyncRunAuditNameLengthRule(max_length=1000), CappedSyncRunAuditRequiredUnitRule(message="capped sync run audit needs an entry"), CappedSyncRunAuditActiveGuardRule(limit=3.0), CappedSyncRunAuditRequiredNameRule(message="capped sync run audit needs this field"), CappedSyncRunAuditMarginRangeRule(min=5.5, max=1040.8)],
    )


class CappedSyncRunAuditAdjuster(Protocol):
    """One step of the capped sync run audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedSyncRunAudit, value: float) -> float: ...


@dataclass
class PercentCappedSyncRunAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedSyncRunAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedSyncRunAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedSyncRunAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCappedSyncRunAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedSyncRunAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedSyncRunAuditMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: CappedSyncRunAudit, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class FlaggedCappedSyncRunAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedSyncRunAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitCappedSyncRunAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: CappedSyncRunAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedSyncRunAuditEngine:
    """Runs the capped sync run audit steps in order and keeps a trace of each."""

    steps: list[CappedSyncRunAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedSyncRunAudit) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[CappedSyncRunAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_sync_run_audit_engine(flags: Registry) -> CappedSyncRunAuditEngine:
    return CappedSyncRunAuditEngine(
        steps=[PercentCappedSyncRunAuditAdjuster(percent=-24.2), CapCappedSyncRunAuditAdjuster(cap=21420.0), RoundingCappedSyncRunAuditAdjuster(step=0.05), CappedSyncRunAuditMarginOffsetAdjuster(weight=0.84), FlaggedCappedSyncRunAuditAdjuster(flags=flags, flag="capped-sync-run-audit-capped", percent=-6.1), UnitCappedSyncRunAuditAdjuster(factors={"south": 0.99, "west": 1.19})],
        trace=[],
        floor=1.1,
        ceiling=63862.0,
    )


@dataclass
class CappedSyncRunAuditView:
    """How screens and exports show a capped sync run audit."""

    code: str
    name: str
    unit_text: str
    title: str
    dataset_id: str
    owner_id: str
    active: str
    margin: str
    retries: str
    contact_email: str
    status_label: str


def to_capped_sync_run_audit_view(item: CappedSyncRunAudit) -> CappedSyncRunAuditView:
    return CappedSyncRunAuditView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 120),
        unit_text=item.unit,
        title=item.title,
        dataset_id=item.dataset_id,
        owner_id=truncate(item.owner_id, 80),
        active=f"{item.active}",
        margin=format(item.margin, ".2f"),
        retries=str(item.retries),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_capped_sync_run_audit_views(items: list[CappedSyncRunAudit]) -> list[CappedSyncRunAuditView]:
    views: list[CappedSyncRunAuditView] = []
    for item in items:
        views.append(to_capped_sync_run_audit_view(item))
    return views


def sum_capped_sync_run_audit_view(view: CappedSyncRunAuditView) -> float:
    parsed_margin = float(view.margin)
    parsed_retries = int(view.retries)
    return parsed_margin + float(parsed_retries)


def capped_sync_run_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63282.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63282.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_sync_run_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
