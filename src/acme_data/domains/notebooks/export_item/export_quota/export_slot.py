"""Export slots: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.policy.global_schedule_entry import (
    GlobalScheduleEntry,
    classify_global_schedule_entry,
)
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ExportSlotStatus(StrEnum):
    """Where a export slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExportSlot:
    """The record of a export slot and its current status."""

    code: str
    name: str
    ceiling: float
    channel: str
    margin: float
    source: str
    status: ExportSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExportSlotStatus) -> bool:
        match self.status:
            case ExportSlotStatus.REQUESTED:
                return next_ == ExportSlotStatus.GRANTED
            case ExportSlotStatus.GRANTED:
                return next_ == ExportSlotStatus.REVOKED
            case ExportSlotStatus.REVOKED:
                return next_ == ExportSlotStatus.EXPIRED
        return False

    def move_to(self, next_: ExportSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(self.ceiling - self.margin, 2)

    def copy(self) -> ExportSlot:
        return ExportSlot(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            channel=self.channel,
            margin=self.margin,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_export_slot(code: str, name: str) -> ExportSlot:
    """Starts a export slot in status requested."""
    return ExportSlot(
        code=code,
        name=name,
        ceiling=0.0,
        channel="",
        margin=0.0,
        source="",
        status=ExportSlotStatus.REQUESTED,
    )


class ExportSlotRule(Protocol):
    """A rule a export slot must pass. Check returns its problems, or none."""

    def check(self, item: ExportSlot) -> list[str]: ...


@dataclass
class ExportSlotCodePrefixRule:
    prefix: str

    def check(self, item: ExportSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportSlotRequiredSourceRule:
    message: str

    def check(self, item: ExportSlot) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportSlotNameLengthRule:
    max_length: int

    def check(self, item: ExportSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportSlotValidator:
    """Runs every rule of a export slot."""

    rules: list[ExportSlotRule]

    def validate(self, item: ExportSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_slot_validator() -> ExportSlotValidator:
    return ExportSlotValidator(
        rules=[ExportSlotCodePrefixRule(prefix="X"), ExportSlotRequiredSourceRule(message="export slot needs this field"), ExportSlotNameLengthRule(max_length=80)],
    )


@dataclass
class ExportSlotView:
    """How screens and exports show a export slot."""

    code: str
    name_text: str
    ceiling_text: str
    channel_text: str
    margin_text: str
    source_text: str
    status_label: str


def to_export_slot_view(item: ExportSlot) -> ExportSlotView:
    return ExportSlotView(
        code=item.code,
        name_text=item.name,
        ceiling_text=format(item.ceiling, ".2f"),
        channel_text=item.channel,
        margin_text=format(item.margin, ".2f"),
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_export_slot_views(items: list[ExportSlot]) -> list[ExportSlotView]:
    views: list[ExportSlotView] = []
    for item in items:
        views.append(to_export_slot_view(item))
    return views


def sum_export_slot_view(view: ExportSlotView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_margin = float(view.margin_text)
    return parsed_ceiling + parsed_margin


def export_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def export_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_global_schedule_entries_for_slot(items: list[GlobalScheduleEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_export_slots_from_entry(items: list[GlobalScheduleEntry]) -> list[ExportSlot]:
    out: list[ExportSlot] = []
    for item in items:
        derived = new_export_slot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_export_slot(item: ExportSlot) -> str:
    return classify_global_schedule_entry(item.adjusted_value())
