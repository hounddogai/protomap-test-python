"""Regional access request exceptions: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.governance.purpose.purpose_forecast.fallback_purpose_forecast import (
    normalize_fallback_purpose_forecast_code,
)
from acme_data.domains.governance.purpose.purpose_forecast.primary_purpose_notice import PrimaryPurposeNotice
from acme_data.kit.text import normalize, truncate


class RegionalAccessRequestExceptionStatus(StrEnum):
    """Where a regional access request exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalAccessRequestException:
    """A regional access request exception. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    owner_team: str
    batch_size: int
    watermark: int
    attempts: int
    freshness_hours: int
    null_ratio: float
    grace_days: int
    threshold: float
    status: RegionalAccessRequestExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAccessRequestExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalAccessRequestExceptionStatus) -> bool:
        match self.status:
            case RegionalAccessRequestExceptionStatus.OPEN:
                return next_ == RegionalAccessRequestExceptionStatus.REOPENED
            case RegionalAccessRequestExceptionStatus.IN_REVIEW:
                return next_ == RegionalAccessRequestExceptionStatus.REOPENED or next_ == RegionalAccessRequestExceptionStatus.ARCHIVED
            case RegionalAccessRequestExceptionStatus.RESOLVED:
                return next_ == RegionalAccessRequestExceptionStatus.REOPENED or next_ == RegionalAccessRequestExceptionStatus.ARCHIVED
            case RegionalAccessRequestExceptionStatus.REOPENED:
                match next_:
                    case RegionalAccessRequestExceptionStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalAccessRequestExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional access request exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(float(self.batch_size) + self.null_ratio, 2)

    def copy(self) -> RegionalAccessRequestException:
        return RegionalAccessRequestException(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            watermark=self.watermark,
            attempts=self.attempts,
            freshness_hours=self.freshness_hours,
            null_ratio=self.null_ratio,
            grace_days=self.grace_days,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_access_request_exception(code: str, title: str) -> RegionalAccessRequestException:
    """Starts a regional access request exception in status open."""
    return RegionalAccessRequestException(
        code=code,
        title=title,
        bytes_scanned=0,
        owner_team="",
        batch_size=0,
        watermark=0,
        attempts=0,
        freshness_hours=0,
        null_ratio=0.0,
        grace_days=0,
        threshold=0.0,
        status=RegionalAccessRequestExceptionStatus.OPEN,
    )


@dataclass
class RegionalAccessRequestExceptionView:
    """How screens and exports show a regional access request exception."""

    code: str
    title: str
    bytes_scanned: str
    owner_team: str
    batch_size: str
    watermark: str
    attempts: str
    freshness_hours_text: str
    null_ratio: str
    grace_days: str
    threshold: str
    status_label: str


def to_regional_access_request_exception_view(
    item: RegionalAccessRequestException,
) -> RegionalAccessRequestExceptionView:
    return RegionalAccessRequestExceptionView(
        code=truncate(item.code, 40),
        title=item.title,
        bytes_scanned=str(item.bytes_scanned),
        owner_team=item.owner_team,
        batch_size=str(item.batch_size),
        watermark=str(item.watermark),
        attempts=str(item.attempts),
        freshness_hours_text=str(item.freshness_hours),
        null_ratio=format(item.null_ratio, ".2f"),
        grace_days=str(item.grace_days),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_access_request_exception_views(
    items: list[RegionalAccessRequestException],
) -> list[RegionalAccessRequestExceptionView]:
    views: list[RegionalAccessRequestExceptionView] = []
    for item in items:
        views.append(to_regional_access_request_exception_view(item))
    return views


def sum_regional_access_request_exception_view(view: RegionalAccessRequestExceptionView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_batch_size = int(view.batch_size)
    parsed_watermark = int(view.watermark)
    return float(parsed_bytes_scanned) + float(parsed_batch_size) + float(parsed_watermark)


def normalize_regional_access_request_exception_code(code: str) -> str:
    """Puts a regional access request exception code in its canonical RARE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RARE-"):
        return clean
    return f"RARE-{clean.replace(' ', '-')}"


def regional_access_request_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96811.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96811.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_access_request_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_primary_purpose_notices_for_exception(items: list[PrimaryPurposeNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_regional_access_request_exceptions_from_notice(
    items: list[PrimaryPurposeNotice],
) -> list[RegionalAccessRequestException]:
    out: list[RegionalAccessRequestException] = []
    for item in items:
        derived = new_regional_access_request_exception(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_regional_access_request_exception(item: RegionalAccessRequestException) -> str:
    return normalize_fallback_purpose_forecast_code(item.code)
