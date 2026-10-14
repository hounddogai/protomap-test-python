"""Check run requests: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.reservation.incident_reservation import (
    IncidentReservation,
    incident_reservation_weight,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CheckRunRequestStatus(StrEnum):
    """Where a check run request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CheckRunRequest:
    """A check run request. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    expires_at: int
    minimum: float
    capacity: int
    dataset_id: str
    owner_team: str
    created_at: int
    priority: int
    visible: bool
    status: CheckRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CheckRunRequestStatus) -> bool:
        match self.status:
            case CheckRunRequestStatus.PROPOSED:
                match next_:
                    case CheckRunRequestStatus.WITHDRAWN:
                        return True
                return False
            case CheckRunRequestStatus.APPROVED:
                return next_ == CheckRunRequestStatus.REJECTED
            case CheckRunRequestStatus.REJECTED:
                return next_ == CheckRunRequestStatus.WITHDRAWN
        return False

    def move_to(self, next_: CheckRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'check run request'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.minimum * self.threshold, 2)

    def copy(self) -> CheckRunRequest:
        return CheckRunRequest(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            expires_at=self.expires_at,
            minimum=self.minimum,
            capacity=self.capacity,
            dataset_id=self.dataset_id,
            owner_team=self.owner_team,
            created_at=self.created_at,
            priority=self.priority,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_check_run_request(code: str, title: str) -> CheckRunRequest:
    """Starts a check run request in status proposed."""
    return CheckRunRequest(
        code=code,
        title=title,
        threshold=0.0,
        expires_at=0,
        minimum=0.0,
        capacity=0,
        dataset_id="",
        owner_team="",
        created_at=0,
        priority=0,
        visible=False,
        status=CheckRunRequestStatus.PROPOSED,
    )


class CheckRunRequestRule(Protocol):
    """A rule a check run request must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunRequest) -> list[str]: ...


@dataclass
class CheckRunRequestRequiredTitleRule:
    message: str

    def check(self, item: CheckRunRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunRequestOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CheckRunRequest) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunRequestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunRequest) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunRequestRequiredOwnerTeamRule:
    message: str

    def check(self, item: CheckRunRequest) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunRequestCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunRequestValidator:
    """Runs every rule of a check run request."""

    rules: list[CheckRunRequestRule]

    def validate(self, item: CheckRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_request_validator() -> CheckRunRequestValidator:
    return CheckRunRequestValidator(
        rules=[CheckRunRequestRequiredTitleRule(message="check run request needs this field"), CheckRunRequestOwnerTeamLengthRule(max_length=3600), CheckRunRequestExpiresAtRangeRule(min=16, max=32), CheckRunRequestRequiredOwnerTeamRule(message="check run request needs an entry"), CheckRunRequestCodeLengthRule(max_length=16)],
    )


class CheckRunRequestModifier(Protocol):
    """One step of the check run request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunRequest, value: float) -> float: ...


@dataclass
class FlaggedCheckRunRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamCheckRunRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: CheckRunRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCheckRunRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunRequestEngine:
    """Runs the check run request steps in order and keeps a trace of each."""

    steps: list[CheckRunRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CheckRunRequest) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_check_run_request_engine(flags: Registry) -> CheckRunRequestEngine:
    return CheckRunRequestEngine(
        steps=[FlaggedCheckRunRequestAdjuster(flags=flags, flag="check-run-request-global", percent=-1.9), OwnerTeamCheckRunRequestAdjuster(factors={"south": 1.34, "central": 1.36}), PercentCheckRunRequestAdjuster(percent=-8.5)],
        trace=[],
        floor=4.5,
        ceiling=11003.0,
    )


@dataclass
class CheckRunRequestView:
    """How screens and exports show a check run request."""

    code_text: str
    title_text: str
    threshold_text: str
    expires_at: str
    minimum_text: str
    capacity: str
    dataset_id: str
    owner_team_text: str
    created_at: str
    priority_text: str
    visible: str
    status_label: str


def to_check_run_request_view(item: CheckRunRequest) -> CheckRunRequestView:
    return CheckRunRequestView(
        code_text=truncate(item.code, 120),
        title_text=item.title,
        threshold_text=format(item.threshold, ".2f"),
        expires_at=str(item.expires_at),
        minimum_text=format(item.minimum, ".2f"),
        capacity=str(item.capacity),
        dataset_id=item.dataset_id,
        owner_team_text=item.owner_team,
        created_at=str(item.created_at),
        priority_text=str(item.priority),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_check_run_request_views(items: list[CheckRunRequest]) -> list[CheckRunRequestView]:
    views: list[CheckRunRequestView] = []
    for item in items:
        views.append(to_check_run_request_view(item))
    return views


def sum_check_run_request_view(view: CheckRunRequestView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_expires_at = int(view.expires_at)
    parsed_minimum = float(view.minimum_text)
    return parsed_threshold + float(parsed_expires_at) + parsed_minimum


def normalize_check_run_request_code(code: str) -> str:
    """Puts a check run request code in its canonical CRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRR-"):
        return clean
    return f"CRR-{clean.replace(' ', '-')}"


def probe_check_run_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_incident_reservations_for_request(items: list[IncidentReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_check_run_requests_from_reservation(items: list[IncidentReservation]) -> list[CheckRunRequest]:
    out: list[CheckRunRequest] = []
    for item in items:
        derived = new_check_run_request(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_check_run_request(item: CheckRunRequest) -> float:
    return incident_reservation_weight(1, True)
