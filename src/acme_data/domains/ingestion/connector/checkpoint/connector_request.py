"""Connector requests: the record, its views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConnectorRequestStatus(StrEnum):
    """Where a connector request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConnectorRequest:
    """A connector request as the connector team keeps it."""

    code: str
    name: str
    duration_minutes: int
    updated_at: int
    country: str
    status: ConnectorRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConnectorRequestStatus) -> bool:
        match self.status:
            case ConnectorRequestStatus.REQUESTED:
                return next_ == ConnectorRequestStatus.GRANTED or next_ == ConnectorRequestStatus.EXPIRED
            case ConnectorRequestStatus.GRANTED:
                return next_ == ConnectorRequestStatus.EXPIRED
            case ConnectorRequestStatus.REVOKED:
                match next_:
                    case ConnectorRequestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(float(self.updated_at) + float(self.duration_minutes), 2)

    def copy(self) -> ConnectorRequest:
        return ConnectorRequest(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            updated_at=self.updated_at,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_connector_request(code: str, name: str) -> ConnectorRequest:
    """Starts a connector request in status requested."""
    return ConnectorRequest(
        code=code,
        name=name,
        duration_minutes=0,
        updated_at=0,
        country="",
        status=ConnectorRequestStatus.REQUESTED,
    )


@dataclass
class ConnectorRequestView:
    """How screens and exports show a connector request."""

    code: str
    name: str
    duration_minutes_text: str
    updated_at: str
    country: str
    status_label: str


def to_connector_request_view(item: ConnectorRequest) -> ConnectorRequestView:
    return ConnectorRequestView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 40),
        duration_minutes_text=str(item.duration_minutes),
        updated_at=str(item.updated_at),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_connector_request_views(items: list[ConnectorRequest]) -> list[ConnectorRequestView]:
    views: list[ConnectorRequestView] = []
    for item in items:
        views.append(to_connector_request_view(item))
    return views


def sum_connector_request_view(view: ConnectorRequestView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_duration_minutes) + float(parsed_updated_at)


@dataclass
class ConnectorRequestReport:
    """Totals of connector requests by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_connector_request_report(
    title: str,
    items: list[ConnectorRequest],
    clock: Clock,
) -> ConnectorRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return ConnectorRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def connector_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_connector_request(score: float) -> str:
    """Names the band a connector request score falls in."""
    if score < 4.9:
        return "ok"
    if score < 6.2:
        return "medium"
    if score < 12.9:
        return "low"
    if score < 50.4:
        return "high"
    return "critical"
