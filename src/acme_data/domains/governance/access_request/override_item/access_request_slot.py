"""Access request slots: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.segment.audit_entry import AuditEntry
from acme_data.domains.governance.audit.segment.audit_record import normalize_audit_record_code
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AccessRequestSlotStatus(StrEnum):
    """Where a access request slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AccessRequestSlot:
    """One access request slot, with what the planners need to act on it."""

    code: str
    title: str
    unit: str
    retries: int
    drift: float
    discount: float
    region: str
    locale: str
    category: str
    budget: float
    status: AccessRequestSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestSlotStatus) -> bool:
        match self.status:
            case AccessRequestSlotStatus.REQUESTED:
                return next_ == AccessRequestSlotStatus.REVOKED
            case AccessRequestSlotStatus.GRANTED:
                return next_ == AccessRequestSlotStatus.REVOKED or next_ == AccessRequestSlotStatus.EXPIRED
            case AccessRequestSlotStatus.REVOKED:
                match next_:
                    case AccessRequestSlotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(self.drift - self.budget, 2)

    def copy(self) -> AccessRequestSlot:
        return AccessRequestSlot(
            code=self.code,
            title=self.title,
            unit=self.unit,
            retries=self.retries,
            drift=self.drift,
            discount=self.discount,
            region=self.region,
            locale=self.locale,
            category=self.category,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_access_request_slot(code: str, title: str) -> AccessRequestSlot:
    """Starts a access request slot in status requested."""
    return AccessRequestSlot(
        code=code,
        title=title,
        unit="",
        retries=0,
        drift=0.0,
        discount=0.0,
        region="",
        locale="",
        category="",
        budget=0.0,
        status=AccessRequestSlotStatus.REQUESTED,
    )


class AccessRequestSlotRule(Protocol):
    """A rule a access request slot must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestSlot) -> list[str]: ...


@dataclass
class AccessRequestSlotRegionLengthRule:
    max_length: int

    def check(self, item: AccessRequestSlot) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestSlotCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestSlotRetriesRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestSlot) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestSlotDriftRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestSlot) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestSlotTitleLengthRule:
    max_length: int

    def check(self, item: AccessRequestSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestSlotValidator:
    """Runs every rule of a access request slot."""

    rules: list[AccessRequestSlotRule]

    def validate(self, item: AccessRequestSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_slot_validator() -> AccessRequestSlotValidator:
    return AccessRequestSlotValidator(
        rules=[AccessRequestSlotRegionLengthRule(max_length=3600), AccessRequestSlotCodePrefixRule(prefix="REF"), AccessRequestSlotRetriesRangeRule(min=16, max=1000), AccessRequestSlotDriftRangeRule(min=3.8, max=3786.6), AccessRequestSlotTitleLengthRule(max_length=120)],
    )


class AccessRequestSlotAdjuster(Protocol):
    """One step of the access request slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestSlot, value: float) -> float: ...


@dataclass
class AccessRequestSlotBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: AccessRequestSlot, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class RoundingAccessRequestSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAccessRequestSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AccessRequestSlotEngine:
    """Runs the access request slot steps in order and keeps a trace of each."""

    steps: list[AccessRequestSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AccessRequestSlot) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_access_request_slot_engine() -> AccessRequestSlotEngine:
    return AccessRequestSlotEngine(
        steps=[AccessRequestSlotBudgetOffsetAdjuster(weight=0.03), RoundingAccessRequestSlotAdjuster(step=5.0), TieredAccessRequestSlotAdjuster(bounds=[141.0, 6098.0, 7766.0], rates=[0.87, 1.06, 0.93])],
        trace=[],
        floor=3.4,
        ceiling=69253.3,
    )


@dataclass
class AccessRequestSlotView:
    """How screens and exports show a access request slot."""

    code_text: str
    title: str
    unit: str
    retries: str
    drift: str
    discount: str
    region: str
    locale: str
    category: str
    budget: str
    status_label: str


def to_access_request_slot_view(item: AccessRequestSlot) -> AccessRequestSlotView:
    return AccessRequestSlotView(
        code_text=item.code,
        title=item.title,
        unit=item.unit,
        retries=str(item.retries),
        drift=format(item.drift, ".2f"),
        discount=format(item.discount, ".2f"),
        region=item.region,
        locale=truncate(item.locale, 64),
        category=item.category,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_slot_views(items: list[AccessRequestSlot]) -> list[AccessRequestSlotView]:
    views: list[AccessRequestSlotView] = []
    for item in items:
        views.append(to_access_request_slot_view(item))
    return views


def sum_access_request_slot_view(view: AccessRequestSlotView) -> float:
    parsed_retries = int(view.retries)
    parsed_drift = float(view.drift)
    parsed_discount = float(view.discount)
    return float(parsed_retries) + parsed_drift + parsed_discount


def access_request_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_access_request_slot_code(code: str) -> str:
    """Puts a access request slot code in its canonical ARS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARS-"):
        return clean
    return f"ARS-{clean.replace(' ', '-')}"


def summarize_audit_entries_for_slot(items: list[AuditEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_access_request_slots_from_entry(items: list[AuditEntry]) -> list[AccessRequestSlot]:
    out: list[AccessRequestSlot] = []
    for item in items:
        derived = new_access_request_slot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_access_request_slot(item: AccessRequestSlot) -> str:
    return normalize_audit_record_code(item.code)
