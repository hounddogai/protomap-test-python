"""Fallback variant cycles: the record, its views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class FallbackVariantCycleStatus(StrEnum):
    """Where a fallback variant cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackVariantCycle:
    """A fallback variant cycle. Its code is unique within a tenant."""

    code: str
    name: str
    model_id: str
    freshness_hours: int
    ratio: float
    contact_email: str
    status: FallbackVariantCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackVariantCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackVariantCycleStatus) -> bool:
        match self.status:
            case FallbackVariantCycleStatus.CREATED:
                match next_:
                    case FallbackVariantCycleStatus.VALIDATED | FallbackVariantCycleStatus.RETIRED:
                        return True
                return False
            case FallbackVariantCycleStatus.VALIDATED:
                match next_:
                    case FallbackVariantCycleStatus.PUBLISHED:
                        return True
                return False
            case FallbackVariantCycleStatus.PUBLISHED:
                match next_:
                    case FallbackVariantCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackVariantCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback variant cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_total(self) -> float:
        return round(float(self.freshness_hours) * self.ratio, 2)

    def copy(self) -> FallbackVariantCycle:
        return FallbackVariantCycle(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            freshness_hours=self.freshness_hours,
            ratio=self.ratio,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_variant_cycle(code: str, name: str) -> FallbackVariantCycle:
    """Starts a fallback variant cycle in status created."""
    return FallbackVariantCycle(
        code=code,
        name=name,
        model_id="",
        freshness_hours=0,
        ratio=0.0,
        contact_email="",
        status=FallbackVariantCycleStatus.CREATED,
    )


@dataclass
class FallbackVariantCycleView:
    """How screens and exports show a fallback variant cycle."""

    code_text: str
    name_text: str
    model_id: str
    freshness_hours: str
    ratio_text: str
    contact_email: str
    status_label: str


def to_fallback_variant_cycle_view(item: FallbackVariantCycle) -> FallbackVariantCycleView:
    return FallbackVariantCycleView(
        code_text=item.code,
        name_text=truncate(item.name, 64),
        model_id=truncate(item.model_id, 120),
        freshness_hours=str(item.freshness_hours),
        ratio_text=format(item.ratio, ".2f"),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_variant_cycle_views(items: list[FallbackVariantCycle]) -> list[FallbackVariantCycleView]:
    views: list[FallbackVariantCycleView] = []
    for item in items:
        views.append(to_fallback_variant_cycle_view(item))
    return views


def sum_fallback_variant_cycle_view(view: FallbackVariantCycleView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_freshness_hours) + parsed_ratio


def fallback_variant_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16711.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16711.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_fallback_variant_cycle_code(code: str) -> str:
    """Puts a fallback variant cycle code in its canonical FVC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVC-"):
        return clean
    return f"FVC-{clean.replace(' ', '-')}"


def fallback_variant_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
