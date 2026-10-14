"""Primary connector ledgers: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryConnectorLedgerStatus(StrEnum):
    """Where a primary connector ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryConnectorLedger:
    """One primary connector ledger, with what the planners need to act on it."""

    code: str
    name: str
    attributes: dict[str, str]
    minimum: float
    window_days: int
    unit: str
    job_id: str
    created_at: int
    watermark: int
    accuracy: float
    floor_value: float
    status: PrimaryConnectorLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConnectorLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConnectorLedgerStatus) -> bool:
        match self.status:
            case PrimaryConnectorLedgerStatus.DRAFT:
                match next_:
                    case PrimaryConnectorLedgerStatus.SUSPENDED:
                        return True
                return False
            case PrimaryConnectorLedgerStatus.PENDING:
                return next_ == PrimaryConnectorLedgerStatus.SUSPENDED or next_ == PrimaryConnectorLedgerStatus.CLOSED
            case PrimaryConnectorLedgerStatus.ACTIVE:
                return next_ == PrimaryConnectorLedgerStatus.SUSPENDED or next_ == PrimaryConnectorLedgerStatus.CLOSED
            case PrimaryConnectorLedgerStatus.SUSPENDED:
                match next_:
                    case PrimaryConnectorLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryConnectorLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary connector ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(self.minimum + float(self.watermark), 2)

    def copy(self) -> PrimaryConnectorLedger:
        return PrimaryConnectorLedger(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            minimum=self.minimum,
            window_days=self.window_days,
            unit=self.unit,
            job_id=self.job_id,
            created_at=self.created_at,
            watermark=self.watermark,
            accuracy=self.accuracy,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_connector_ledger(code: str, name: str) -> PrimaryConnectorLedger:
    """Starts a primary connector ledger in status draft."""
    return PrimaryConnectorLedger(
        code=code,
        name=name,
        attributes={},
        minimum=0.0,
        window_days=0,
        unit="",
        job_id="",
        created_at=0,
        watermark=0,
        accuracy=0.0,
        floor_value=0.0,
        status=PrimaryConnectorLedgerStatus.DRAFT,
    )


class PrimaryConnectorLedgerRule(Protocol):
    """A rule a primary connector ledger must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConnectorLedger) -> list[str]: ...


@dataclass
class PrimaryConnectorLedgerJobIdLengthRule:
    max_length: int

    def check(self, item: PrimaryConnectorLedger) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConnectorLedgerUnitLengthRule:
    max_length: int

    def check(self, item: PrimaryConnectorLedger) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConnectorLedgerCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryConnectorLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConnectorLedgerValidator:
    """Runs every rule of a primary connector ledger."""

    rules: list[PrimaryConnectorLedgerRule]

    def validate(self, item: PrimaryConnectorLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryConnectorLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConnectorLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_connector_ledger_validator() -> PrimaryConnectorLedgerValidator:
    return PrimaryConnectorLedgerValidator(
        rules=[PrimaryConnectorLedgerJobIdLengthRule(max_length=120), PrimaryConnectorLedgerUnitLengthRule(max_length=1000), PrimaryConnectorLedgerCodeLengthRule(max_length=80)],
    )


@dataclass
class PrimaryConnectorLedgerView:
    """How screens and exports show a primary connector ledger."""

    code: str
    name: str
    minimum_text: str
    window_days: str
    unit_text: str
    job_id: str
    created_at: str
    watermark_text: str
    accuracy: str
    floor_value: str
    status_label: str


def to_primary_connector_ledger_view(item: PrimaryConnectorLedger) -> PrimaryConnectorLedgerView:
    return PrimaryConnectorLedgerView(
        code=item.code,
        name=item.name,
        minimum_text=format(item.minimum, ".2f"),
        window_days=str(item.window_days),
        unit_text=truncate(item.unit, 64),
        job_id=truncate(item.job_id, 64),
        created_at=str(item.created_at),
        watermark_text=str(item.watermark),
        accuracy=format(item.accuracy, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_connector_ledger_views(items: list[PrimaryConnectorLedger]) -> list[PrimaryConnectorLedgerView]:
    views: list[PrimaryConnectorLedgerView] = []
    for item in items:
        views.append(to_primary_connector_ledger_view(item))
    return views


def sum_primary_connector_ledger_view(view: PrimaryConnectorLedgerView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_window_days = int(view.window_days)
    parsed_created_at = int(view.created_at)
    return parsed_minimum + float(parsed_window_days) + float(parsed_created_at)


def primary_connector_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22708.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22708.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_connector_ledger_code(code: str) -> str:
    """Puts a primary connector ledger code in its canonical PCL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCL-"):
        return clean
    return f"PCL-{clean.replace(' ', '-')}"


def primary_connector_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def primary_connector_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
