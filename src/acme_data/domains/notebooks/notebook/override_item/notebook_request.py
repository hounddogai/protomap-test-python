"""Notebook requests: the record, its views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class NotebookRequestStatus(StrEnum):
    """Where a notebook request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class NotebookRequest:
    """A notebook request as the notebook team keeps it."""

    code: str
    name: str
    model_id: str
    notes: str
    created_at: int
    maximum: float
    phone: str
    tags: list[str]
    channel: str
    status: NotebookRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: NotebookRequestStatus) -> bool:
        match self.status:
            case NotebookRequestStatus.PLANNED:
                return next_ == NotebookRequestStatus.IN_PROGRESS or next_ == NotebookRequestStatus.CANCELLED
            case NotebookRequestStatus.SCHEDULED:
                match next_:
                    case NotebookRequestStatus.COMPLETED:
                        return True
                return False
            case NotebookRequestStatus.IN_PROGRESS:
                match next_:
                    case NotebookRequestStatus.COMPLETED | NotebookRequestStatus.CANCELLED:
                        return True
                return False
            case NotebookRequestStatus.COMPLETED:
                return next_ == NotebookRequestStatus.CANCELLED
        return False

    def move_to(self, next_: NotebookRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'notebook request'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(self.maximum * float(self.created_at), 2)

    def copy(self) -> NotebookRequest:
        return NotebookRequest(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            notes=self.notes,
            created_at=self.created_at,
            maximum=self.maximum,
            phone=self.phone,
            tags=self.tags,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_notebook_request(code: str, name: str) -> NotebookRequest:
    """Starts a notebook request in status planned."""
    return NotebookRequest(
        code=code,
        name=name,
        model_id="",
        notes="",
        created_at=0,
        maximum=0.0,
        phone="",
        tags=[],
        channel="",
        status=NotebookRequestStatus.PLANNED,
    )


@dataclass
class NotebookRequestView:
    """How screens and exports show a notebook request."""

    code_text: str
    name: str
    model_id: str
    notes: str
    created_at: str
    maximum: str
    phone: str
    channel_text: str
    status_label: str


def to_notebook_request_view(item: NotebookRequest) -> NotebookRequestView:
    return NotebookRequestView(
        code_text=item.code,
        name=item.name,
        model_id=truncate(item.model_id, 80),
        notes=truncate(item.notes, 80),
        created_at=str(item.created_at),
        maximum=format(item.maximum, ".2f"),
        phone=item.phone,
        channel_text=truncate(item.channel, 120),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_request_views(items: list[NotebookRequest]) -> list[NotebookRequestView]:
    views: list[NotebookRequestView] = []
    for item in items:
        views.append(to_notebook_request_view(item))
    return views


def sum_notebook_request_view(view: NotebookRequestView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_maximum = float(view.maximum)
    return float(parsed_created_at) + parsed_maximum


def notebook_request_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_notebook_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_notebook_request_code(code: str) -> str:
    """Puts a notebook request code in its canonical NR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NR-"):
        return clean
    return f"NR-{clean.replace(' ', '-')}"
