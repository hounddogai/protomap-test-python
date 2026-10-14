"""Shadow templates: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ShadowTemplateStatus(StrEnum):
    """Where a shadow template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ShadowTemplate:
    """A shadow template as the shadow team keeps it."""

    code: str
    name: str
    margin: float
    visible: bool
    updated_at: int
    null_ratio: float
    notes: str
    region: str
    created_at: int
    status: ShadowTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ShadowTemplateStatus) -> bool:
        match self.status:
            case ShadowTemplateStatus.NEW:
                return next_ == ShadowTemplateStatus.QUEUED or next_ == ShadowTemplateStatus.FAILED
            case ShadowTemplateStatus.QUEUED:
                return next_ == ShadowTemplateStatus.DONE
            case ShadowTemplateStatus.RUNNING:
                return next_ == ShadowTemplateStatus.DONE or next_ == ShadowTemplateStatus.FAILED
            case ShadowTemplateStatus.DONE:
                match next_:
                    case ShadowTemplateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'shadow template'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.updated_at) * float(self.created_at), 2)

    def copy(self) -> ShadowTemplate:
        return ShadowTemplate(
            code=self.code,
            name=self.name,
            margin=self.margin,
            visible=self.visible,
            updated_at=self.updated_at,
            null_ratio=self.null_ratio,
            notes=self.notes,
            region=self.region,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_shadow_template(code: str, name: str) -> ShadowTemplate:
    """Starts a shadow template in status new."""
    return ShadowTemplate(
        code=code,
        name=name,
        margin=0.0,
        visible=False,
        updated_at=0,
        null_ratio=0.0,
        notes="",
        region="",
        created_at=0,
        status=ShadowTemplateStatus.NEW,
    )


class ShadowTemplateAdjuster(Protocol):
    """One step of the shadow template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowTemplate, value: float) -> float: ...


@dataclass
class CapShadowTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentShadowTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionShadowTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ShadowTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ShadowTemplateCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ShadowTemplate, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class ShadowTemplateEngine:
    """Runs the shadow template steps in order and keeps a trace of each."""

    steps: list[ShadowTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ShadowTemplate) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_shadow_template_engine() -> ShadowTemplateEngine:
    return ShadowTemplateEngine(
        steps=[CapShadowTemplateAdjuster(cap=28325.0), PercentShadowTemplateAdjuster(percent=-16.5), RegionShadowTemplateAdjuster(factors={"south": 1.36, "north": 1.08, "west": 1.32}), ShadowTemplateCreatedAtOffsetAdjuster(weight=0.26)],
        trace=[],
        floor=2.1,
        ceiling=23806.2,
    )


@dataclass
class ShadowTemplateView:
    """How screens and exports show a shadow template."""

    code: str
    name: str
    margin: str
    visible: str
    updated_at: str
    null_ratio_text: str
    notes: str
    region: str
    created_at: str
    status_label: str


def to_shadow_template_view(item: ShadowTemplate) -> ShadowTemplateView:
    return ShadowTemplateView(
        code=item.code,
        name=item.name,
        margin=format(item.margin, ".2f"),
        visible=f"{item.visible}",
        updated_at=str(item.updated_at),
        null_ratio_text=format(item.null_ratio, ".2f"),
        notes=item.notes,
        region=truncate(item.region, 64),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_template_views(items: list[ShadowTemplate]) -> list[ShadowTemplateView]:
    views: list[ShadowTemplateView] = []
    for item in items:
        views.append(to_shadow_template_view(item))
    return views


def sum_shadow_template_view(view: ShadowTemplateView) -> float:
    parsed_margin = float(view.margin)
    parsed_updated_at = int(view.updated_at)
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_margin + float(parsed_updated_at) + parsed_null_ratio


def probe_shadow_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def shadow_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20832.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20832.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_shadow_template(score: float) -> str:
    """Names the band a shadow template score falls in."""
    if score < 5.7:
        return "medium"
    if score < 38.9:
        return "low"
    if score < 82.0:
        return "high"
    return "minimal"


def shadow_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
