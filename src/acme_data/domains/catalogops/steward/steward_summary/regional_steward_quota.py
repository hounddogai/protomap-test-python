"""Regional steward quotas: the record, its views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalStewardQuotaStatus(StrEnum):
    """Where a regional steward quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalStewardQuota:
    """One regional steward quota, with what the planners need to act on it."""

    code: str
    title: str
    cost: float
    limit: int
    amount: float
    drift: float
    region: str
    version: int
    accuracy: float
    bytes_scanned: int
    discount: float
    status: RegionalStewardQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalStewardQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalStewardQuotaStatus) -> bool:
        match self.status:
            case RegionalStewardQuotaStatus.REQUESTED:
                return next_ == RegionalStewardQuotaStatus.GRANTED or next_ == RegionalStewardQuotaStatus.REVOKED
            case RegionalStewardQuotaStatus.GRANTED:
                return next_ == RegionalStewardQuotaStatus.REVOKED
            case RegionalStewardQuotaStatus.REVOKED:
                return next_ == RegionalStewardQuotaStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalStewardQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional steward quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'regional steward quota'} {self.code}"

    def projected_load(self) -> float:
        return round(self.discount - self.cost, 2)

    def copy(self) -> RegionalStewardQuota:
        return RegionalStewardQuota(
            code=self.code,
            title=self.title,
            cost=self.cost,
            limit=self.limit,
            amount=self.amount,
            drift=self.drift,
            region=self.region,
            version=self.version,
            accuracy=self.accuracy,
            bytes_scanned=self.bytes_scanned,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_steward_quota(code: str, title: str) -> RegionalStewardQuota:
    """Starts a regional steward quota in status requested."""
    return RegionalStewardQuota(
        code=code,
        title=title,
        cost=0.0,
        limit=0,
        amount=0.0,
        drift=0.0,
        region="",
        version=0,
        accuracy=0.0,
        bytes_scanned=0,
        discount=0.0,
        status=RegionalStewardQuotaStatus.REQUESTED,
    )


@dataclass
class RegionalStewardQuotaView:
    """How screens and exports show a regional steward quota."""

    code_text: str
    title: str
    cost: str
    limit_text: str
    amount_text: str
    drift: str
    region: str
    version: str
    accuracy: str
    bytes_scanned_text: str
    discount: str
    status_label: str


def to_regional_steward_quota_view(item: RegionalStewardQuota) -> RegionalStewardQuotaView:
    return RegionalStewardQuotaView(
        code_text=item.code,
        title=truncate(item.title, 40),
        cost=format(item.cost, ".2f"),
        limit_text=str(item.limit),
        amount_text=format(item.amount, ".2f"),
        drift=format(item.drift, ".2f"),
        region=item.region,
        version=str(item.version),
        accuracy=format(item.accuracy, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_steward_quota_views(items: list[RegionalStewardQuota]) -> list[RegionalStewardQuotaView]:
    views: list[RegionalStewardQuotaView] = []
    for item in items:
        views.append(to_regional_steward_quota_view(item))
    return views


def sum_regional_steward_quota_view(view: RegionalStewardQuotaView) -> float:
    parsed_cost = float(view.cost)
    parsed_limit = int(view.limit_text)
    parsed_amount = float(view.amount_text)
    return parsed_cost + float(parsed_limit) + parsed_amount


def regional_steward_quota_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_regional_steward_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-steward-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_steward_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_steward_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
