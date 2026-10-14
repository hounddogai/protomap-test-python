"""Shadow drafts: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ShadowDraftStatus(StrEnum):
    """Where a shadow draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ShadowDraft:
    """A shadow draft as the shadow team keeps it."""

    code: str
    title: str
    retries: int
    segment: str
    notes: str
    status: ShadowDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ShadowDraftStatus) -> bool:
        match self.status:
            case ShadowDraftStatus.REQUESTED:
                match next_:
                    case ShadowDraftStatus.EXPIRED:
                        return True
                return False
            case ShadowDraftStatus.GRANTED:
                return next_ == ShadowDraftStatus.EXPIRED
            case ShadowDraftStatus.REVOKED:
                return next_ == ShadowDraftStatus.EXPIRED
        return False

    def move_to(self, next_: ShadowDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'shadow draft'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> ShadowDraft:
        return ShadowDraft(
            code=self.code,
            title=self.title,
            retries=self.retries,
            segment=self.segment,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_shadow_draft(code: str, title: str) -> ShadowDraft:
    """Starts a shadow draft in status requested."""
    return ShadowDraft(code=code, title=title, retries=0, segment="", notes="", status=ShadowDraftStatus.REQUESTED)


@dataclass
class ShadowDraftView:
    """How screens and exports show a shadow draft."""

    code_text: str
    title: str
    retries: str
    segment: str
    notes: str
    status_label: str


def to_shadow_draft_view(item: ShadowDraft) -> ShadowDraftView:
    return ShadowDraftView(
        code_text=truncate(item.code, 120),
        title=truncate(item.title, 40),
        retries=str(item.retries),
        segment=item.segment,
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_shadow_draft_views(items: list[ShadowDraft]) -> list[ShadowDraftView]:
    views: list[ShadowDraftView] = []
    for item in items:
        views.append(to_shadow_draft_view(item))
    return views


def sum_shadow_draft_view(view: ShadowDraftView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class ShadowDraftReport:
    """Totals of shadow drafts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_shadow_draft_report(title: str, items: list[ShadowDraft], clock: Clock) -> ShadowDraftReport:
    groups: dict[str, list[ShadowDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ShadowDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ShadowDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def shadow_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_shadow_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_shadow_draft_code(code: str) -> str:
    """Puts a shadow draft code in its canonical SD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SD-"):
        return clean
    return f"SD-{clean.replace(' ', '-')}"


def shadow_draft_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
