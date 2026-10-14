"""Global purpose exceptions: the record, its views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class GlobalPurposeExceptionStatus(StrEnum):
    """Where a global purpose exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalPurposeException:
    """A global purpose exception as the purpose team keeps it."""

    code: str
    name: str
    country: str
    version: int
    quantity: int
    watermark: int
    cost: float
    attributes: dict[str, str]
    status: GlobalPurposeExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalPurposeExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalPurposeExceptionStatus) -> bool:
        match self.status:
            case GlobalPurposeExceptionStatus.PROPOSED:
                return next_ == GlobalPurposeExceptionStatus.REJECTED or next_ == GlobalPurposeExceptionStatus.WITHDRAWN
            case GlobalPurposeExceptionStatus.APPROVED:
                return next_ == GlobalPurposeExceptionStatus.REJECTED
            case GlobalPurposeExceptionStatus.REJECTED:
                match next_:
                    case GlobalPurposeExceptionStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalPurposeExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global purpose exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'global purpose exception'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(float(self.version) * float(self.watermark), 2)

    def copy(self) -> GlobalPurposeException:
        return GlobalPurposeException(
            code=self.code,
            name=self.name,
            country=self.country,
            version=self.version,
            quantity=self.quantity,
            watermark=self.watermark,
            cost=self.cost,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_purpose_exception(code: str, name: str) -> GlobalPurposeException:
    """Starts a global purpose exception in status proposed."""
    return GlobalPurposeException(
        code=code,
        name=name,
        country="",
        version=0,
        quantity=0,
        watermark=0,
        cost=0.0,
        attributes={},
        status=GlobalPurposeExceptionStatus.PROPOSED,
    )


@dataclass
class GlobalPurposeExceptionView:
    """How screens and exports show a global purpose exception."""

    code: str
    name_text: str
    country: str
    version: str
    quantity: str
    watermark: str
    cost: str
    status_label: str


def to_global_purpose_exception_view(item: GlobalPurposeException) -> GlobalPurposeExceptionView:
    return GlobalPurposeExceptionView(
        code=item.code,
        name_text=item.name,
        country=truncate(item.country, 40),
        version=str(item.version),
        quantity=str(item.quantity),
        watermark=str(item.watermark),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_purpose_exception_views(items: list[GlobalPurposeException]) -> list[GlobalPurposeExceptionView]:
    views: list[GlobalPurposeExceptionView] = []
    for item in items:
        views.append(to_global_purpose_exception_view(item))
    return views


def sum_global_purpose_exception_view(view: GlobalPurposeExceptionView) -> float:
    parsed_version = int(view.version)
    parsed_quantity = int(view.quantity)
    parsed_watermark = int(view.watermark)
    return float(parsed_version) + float(parsed_quantity) + float(parsed_watermark)


def global_purpose_exception_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def global_purpose_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
