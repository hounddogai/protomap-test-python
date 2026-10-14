"""Default variant mappings: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.experimentation.guardrail.record_item.guardrail_summary import (
    GuardrailSummary,
    normalize_guardrail_summary_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultVariantMappingStatus(StrEnum):
    """Where a default variant mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultVariantMapping:
    """One default variant mapping, with what the planners need to act on it."""

    code: str
    label: str
    contact_email: str
    description: str
    visible: bool
    quantity: int
    capacity: int
    status: DefaultVariantMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultVariantMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultVariantMappingStatus) -> bool:
        match self.status:
            case DefaultVariantMappingStatus.IDLE:
                return next_ == DefaultVariantMappingStatus.READY
            case DefaultVariantMappingStatus.WARMING:
                match next_:
                    case DefaultVariantMappingStatus.DRAINING:
                        return True
                return False
            case DefaultVariantMappingStatus.READY:
                match next_:
                    case DefaultVariantMappingStatus.DRAINING | DefaultVariantMappingStatus.STOPPED:
                        return True
                return False
            case DefaultVariantMappingStatus.DRAINING:
                return next_ == DefaultVariantMappingStatus.STOPPED
        return False

    def move_to(self, next_: DefaultVariantMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default variant mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default variant mapping'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.quantity) * float(self.capacity), 2)

    def copy(self) -> DefaultVariantMapping:
        return DefaultVariantMapping(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            description=self.description,
            visible=self.visible,
            quantity=self.quantity,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_variant_mapping(code: str, label: str) -> DefaultVariantMapping:
    """Starts a default variant mapping in status idle."""
    return DefaultVariantMapping(
        code=code,
        label=label,
        contact_email="",
        description="",
        visible=False,
        quantity=0,
        capacity=0,
        status=DefaultVariantMappingStatus.IDLE,
    )


@dataclass
class DefaultVariantMappingView:
    """How screens and exports show a default variant mapping."""

    code: str
    label: str
    contact_email: str
    description: str
    visible: str
    quantity_text: str
    capacity: str
    status_label: str


def to_default_variant_mapping_view(item: DefaultVariantMapping) -> DefaultVariantMappingView:
    return DefaultVariantMappingView(
        code=item.code,
        label=item.label,
        contact_email=item.contact_email,
        description=truncate(item.description, 120),
        visible=f"{item.visible}",
        quantity_text=str(item.quantity),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_default_variant_mapping_views(items: list[DefaultVariantMapping]) -> list[DefaultVariantMappingView]:
    views: list[DefaultVariantMappingView] = []
    for item in items:
        views.append(to_default_variant_mapping_view(item))
    return views


def sum_default_variant_mapping_view(view: DefaultVariantMappingView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_capacity = int(view.capacity)
    return float(parsed_quantity) + float(parsed_capacity)


def merge_default_variant_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_variant_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31711.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31711.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_variant_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_default_variant_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-variant-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_guardrail_summaries_for_mapping(items: list[GuardrailSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_default_variant_mappings_from_summary(items: list[GuardrailSummary]) -> list[DefaultVariantMapping]:
    out: list[DefaultVariantMapping] = []
    for item in items:
        derived = new_default_variant_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_default_variant_mapping(item: DefaultVariantMapping) -> str:
    return normalize_guardrail_summary_code(item.code)
