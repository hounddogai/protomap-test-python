"""Backfill notices: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.quota.throttle_allocation import throttle_allocation_weight
from acme_data.domains.ingestion.throttle.quota.throttle_request import ThrottleRequest
from acme_data.kit.text import normalize, truncate


class BackfillNoticeStatus(StrEnum):
    """Where a backfill notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BackfillNotice:
    """A backfill notice. Its code is unique within a tenant."""

    code: str
    name: str
    reviewer: str
    notes: str
    weight: float
    threshold: float
    active: bool
    owner_team: str
    column: str
    drift: float
    cost: float
    status: BackfillNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BackfillNoticeStatus) -> bool:
        match self.status:
            case BackfillNoticeStatus.DRAFT:
                return next_ == BackfillNoticeStatus.ACTIVE or next_ == BackfillNoticeStatus.CLOSED
            case BackfillNoticeStatus.PENDING:
                return next_ == BackfillNoticeStatus.ACTIVE or next_ == BackfillNoticeStatus.SUSPENDED
            case BackfillNoticeStatus.ACTIVE:
                match next_:
                    case BackfillNoticeStatus.SUSPENDED:
                        return True
                return False
            case BackfillNoticeStatus.SUSPENDED:
                return next_ == BackfillNoticeStatus.CLOSED
        return False

    def move_to(self, next_: BackfillNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(self.weight - self.cost, 2)

    def copy(self) -> BackfillNotice:
        return BackfillNotice(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            notes=self.notes,
            weight=self.weight,
            threshold=self.threshold,
            active=self.active,
            owner_team=self.owner_team,
            column=self.column,
            drift=self.drift,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_backfill_notice(code: str, name: str) -> BackfillNotice:
    """Starts a backfill notice in status draft."""
    return BackfillNotice(
        code=code,
        name=name,
        reviewer="",
        notes="",
        weight=0.0,
        threshold=0.0,
        active=False,
        owner_team="",
        column="",
        drift=0.0,
        cost=0.0,
        status=BackfillNoticeStatus.DRAFT,
    )


class BackfillNoticeRule(Protocol):
    """A rule a backfill notice must pass. Check returns its problems, or none."""

    def check(self, item: BackfillNotice) -> list[str]: ...


@dataclass
class BackfillNoticeDriftRangeRule:
    min: float
    max: float

    def check(self, item: BackfillNotice) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class BackfillNoticeCostRangeRule:
    min: float
    max: float

    def check(self, item: BackfillNotice) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class BackfillNoticeRequiredReviewerRule:
    message: str

    def check(self, item: BackfillNotice) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillNoticeRequiredNameRule:
    message: str

    def check(self, item: BackfillNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillNoticeNameLengthRule:
    max_length: int

    def check(self, item: BackfillNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BackfillNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class BackfillNoticeValidator:
    """Runs every rule of a backfill notice."""

    rules: list[BackfillNoticeRule]

    def validate(self, item: BackfillNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_notice_validator() -> BackfillNoticeValidator:
    return BackfillNoticeValidator(
        rules=[BackfillNoticeDriftRangeRule(min=0.6, max=2955.2), BackfillNoticeCostRangeRule(min=5.2, max=193.0), BackfillNoticeRequiredReviewerRule(message="backfill notice needs an entry"), BackfillNoticeRequiredNameRule(message="backfill notice needs an entry"), BackfillNoticeNameLengthRule(max_length=16), BackfillNoticeAllowedCodeRule(allowed=[])],
    )


@dataclass
class BackfillNoticeView:
    """How screens and exports show a backfill notice."""

    code_text: str
    name: str
    reviewer: str
    notes: str
    weight_text: str
    threshold: str
    active: str
    owner_team_text: str
    column: str
    drift_text: str
    cost: str
    status_label: str


def to_backfill_notice_view(item: BackfillNotice) -> BackfillNoticeView:
    return BackfillNoticeView(
        code_text=item.code,
        name=truncate(item.name, 120),
        reviewer=item.reviewer,
        notes=truncate(item.notes, 120),
        weight_text=format(item.weight, ".2f"),
        threshold=format(item.threshold, ".2f"),
        active=f"{item.active}",
        owner_team_text=truncate(item.owner_team, 40),
        column=item.column,
        drift_text=format(item.drift, ".2f"),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_notice_views(items: list[BackfillNotice]) -> list[BackfillNoticeView]:
    views: list[BackfillNoticeView] = []
    for item in items:
        views.append(to_backfill_notice_view(item))
    return views


def sum_backfill_notice_view(view: BackfillNoticeView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_threshold = float(view.threshold)
    parsed_drift = float(view.drift_text)
    return parsed_weight + parsed_threshold + parsed_drift


def normalize_backfill_notice_code(code: str) -> str:
    """Puts a backfill notice code in its canonical BN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BN-"):
        return clean
    return f"BN-{clean.replace(' ', '-')}"


def backfill_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84423.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84423.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_throttle_requests_for_notice(items: list[ThrottleRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_backfill_notices_from_request(items: list[ThrottleRequest]) -> list[BackfillNotice]:
    out: list[BackfillNotice] = []
    for item in items:
        derived = new_backfill_notice(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_backfill_notice(item: BackfillNotice) -> float:
    return throttle_allocation_weight(8, True)
