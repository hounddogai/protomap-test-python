"""Connector claims: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ConnectorClaimStatus(StrEnum):
    """Where a connector claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConnectorClaim:
    """A connector claim. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    archived: bool
    quantity: int
    expires_at: int
    category: str
    batch_size: int
    model_id: str
    status: ConnectorClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConnectorClaimStatus) -> bool:
        match self.status:
            case ConnectorClaimStatus.REQUESTED:
                match next_:
                    case ConnectorClaimStatus.REVOKED | ConnectorClaimStatus.EXPIRED:
                        return True
                return False
            case ConnectorClaimStatus.GRANTED:
                match next_:
                    case ConnectorClaimStatus.REVOKED | ConnectorClaimStatus.EXPIRED:
                        return True
                return False
            case ConnectorClaimStatus.REVOKED:
                return next_ == ConnectorClaimStatus.EXPIRED
        return False

    def move_to(self, next_: ConnectorClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(float(self.expires_at) + float(self.batch_size), 2)

    def copy(self) -> ConnectorClaim:
        return ConnectorClaim(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            archived=self.archived,
            quantity=self.quantity,
            expires_at=self.expires_at,
            category=self.category,
            batch_size=self.batch_size,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_connector_claim(code: str, title: str) -> ConnectorClaim:
    """Starts a connector claim in status requested."""
    return ConnectorClaim(
        code=code,
        title=title,
        accuracy=0.0,
        archived=False,
        quantity=0,
        expires_at=0,
        category="",
        batch_size=0,
        model_id="",
        status=ConnectorClaimStatus.REQUESTED,
    )


class ConnectorClaimStep(Protocol):
    """One step of the connector claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorClaim, value: float) -> float: ...


@dataclass
class CapConnectorClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentConnectorClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConnectorClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConnectorClaimEngine:
    """Runs the connector claim steps in order and keeps a trace of each."""

    steps: list[ConnectorClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConnectorClaim) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[ConnectorClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_connector_claim_engine() -> ConnectorClaimEngine:
    return ConnectorClaimEngine(
        steps=[CapConnectorClaimAdjuster(cap=13806.0), PercentConnectorClaimAdjuster(percent=14.7), MinimumConnectorClaimAdjuster(minimum=47.3)],
        trace=[],
        floor=1.6,
        ceiling=6278.3,
    )


@dataclass
class ConnectorClaimView:
    """How screens and exports show a connector claim."""

    code: str
    title: str
    accuracy: str
    archived: str
    quantity: str
    expires_at: str
    category_text: str
    batch_size: str
    model_id_text: str
    status_label: str


def to_connector_claim_view(item: ConnectorClaim) -> ConnectorClaimView:
    return ConnectorClaimView(
        code=item.code,
        title=truncate(item.title, 40),
        accuracy=format(item.accuracy, ".2f"),
        archived=f"{item.archived}",
        quantity=str(item.quantity),
        expires_at=str(item.expires_at),
        category_text=item.category,
        batch_size=str(item.batch_size),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_connector_claim_views(items: list[ConnectorClaim]) -> list[ConnectorClaimView]:
    views: list[ConnectorClaimView] = []
    for item in items:
        views.append(to_connector_claim_view(item))
    return views


def sum_connector_claim_view(view: ConnectorClaimView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_quantity = int(view.quantity)
    parsed_expires_at = int(view.expires_at)
    return parsed_accuracy + float(parsed_quantity) + float(parsed_expires_at)


def classify_connector_claim(score: float) -> str:
    """Names the band a connector claim score falls in."""
    if score < 41.8:
        return "low"
    if score < 42.5:
        return "watch"
    if score < 70.6:
        return "medium"
    return "minimal"


def connector_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69532.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69532.0:
            break
        spent += amount
        accepted += 1
    return accepted


def connector_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_connector_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
