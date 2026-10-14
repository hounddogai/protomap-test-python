"""Cell run schedules: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.notebooks.export_item.record_item.export_record import export_record_weight
from acme_data.domains.notebooks.export_item.record_item.export_threshold import ExportThreshold
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CellRunScheduleStatus(StrEnum):
    """Where a cell run schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CellRunSchedule:
    """The record of a cell run schedule and its current status."""

    code: str
    label: str
    dataset_id: str
    margin: float
    checksum: str
    minimum: float
    maximum: float
    region: str
    archived: bool
    active: bool
    status: CellRunScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CellRunScheduleStatus) -> bool:
        match self.status:
            case CellRunScheduleStatus.DRAFT:
                return next_ == CellRunScheduleStatus.CLOSED
            case CellRunScheduleStatus.PENDING:
                return next_ == CellRunScheduleStatus.SUSPENDED
            case CellRunScheduleStatus.ACTIVE:
                return next_ == CellRunScheduleStatus.SUSPENDED
            case CellRunScheduleStatus.SUSPENDED:
                return next_ == CellRunScheduleStatus.CLOSED
        return False

    def move_to(self, next_: CellRunScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(self.minimum + self.maximum, 2)

    def copy(self) -> CellRunSchedule:
        return CellRunSchedule(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            margin=self.margin,
            checksum=self.checksum,
            minimum=self.minimum,
            maximum=self.maximum,
            region=self.region,
            archived=self.archived,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_cell_run_schedule(code: str, label: str) -> CellRunSchedule:
    """Starts a cell run schedule in status draft."""
    return CellRunSchedule(
        code=code,
        label=label,
        dataset_id="",
        margin=0.0,
        checksum="",
        minimum=0.0,
        maximum=0.0,
        region="",
        archived=False,
        active=False,
        status=CellRunScheduleStatus.DRAFT,
    )


@dataclass
class CellRunScheduleView:
    """How screens and exports show a cell run schedule."""

    code: str
    label: str
    dataset_id_text: str
    margin_text: str
    checksum: str
    minimum: str
    maximum: str
    region: str
    archived: str
    active: str
    status_label: str


def to_cell_run_schedule_view(item: CellRunSchedule) -> CellRunScheduleView:
    return CellRunScheduleView(
        code=truncate(item.code, 64),
        label=item.label,
        dataset_id_text=item.dataset_id,
        margin_text=format(item.margin, ".2f"),
        checksum=item.checksum,
        minimum=format(item.minimum, ".2f"),
        maximum=format(item.maximum, ".2f"),
        region=item.region,
        archived=f"{item.archived}",
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_schedule_views(items: list[CellRunSchedule]) -> list[CellRunScheduleView]:
    views: list[CellRunScheduleView] = []
    for item in items:
        views.append(to_cell_run_schedule_view(item))
    return views


def sum_cell_run_schedule_view(view: CellRunScheduleView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_minimum = float(view.minimum)
    parsed_maximum = float(view.maximum)
    return parsed_margin + parsed_minimum + parsed_maximum


def probe_cell_run_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_cell_run_schedule_code(code: str) -> str:
    """Puts a cell run schedule code in its canonical CRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRS-"):
        return clean
    return f"CRS-{clean.replace(' ', '-')}"


def summarize_export_thresholds_for_schedule(items: list[ExportThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_cell_run_schedules_from_threshold(items: list[ExportThreshold]) -> list[CellRunSchedule]:
    out: list[CellRunSchedule] = []
    for item in items:
        derived = new_cell_run_schedule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_cell_run_schedule(item: CellRunSchedule) -> float:
    return export_record_weight(6, True)
