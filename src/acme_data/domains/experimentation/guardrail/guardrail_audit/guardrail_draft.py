"""Guardrail drafts: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.checkpoint.metric_checkpoint import (
    MetricCheckpoint,
    normalize_metric_checkpoint_code,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GuardrailDraftStatus(StrEnum):
    """Where a guardrail draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GuardrailDraft:
    """The record of a guardrail draft and its current status."""

    code: str
    title: str
    grace_days: int
    minimum: float
    job_id: str
    label: str
    weight: float
    pinned: bool
    status: GuardrailDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GuardrailDraftStatus) -> bool:
        match self.status:
            case GuardrailDraftStatus.PROPOSED:
                return next_ == GuardrailDraftStatus.REJECTED or next_ == GuardrailDraftStatus.WITHDRAWN
            case GuardrailDraftStatus.APPROVED:
                match next_:
                    case GuardrailDraftStatus.REJECTED | GuardrailDraftStatus.WITHDRAWN:
                        return True
                return False
            case GuardrailDraftStatus.REJECTED:
                return next_ == GuardrailDraftStatus.WITHDRAWN
        return False

    def move_to(self, next_: GuardrailDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'guardrail draft'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.grace_days) * self.weight, 2)

    def copy(self) -> GuardrailDraft:
        return GuardrailDraft(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            minimum=self.minimum,
            job_id=self.job_id,
            label=self.label,
            weight=self.weight,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_guardrail_draft(code: str, title: str) -> GuardrailDraft:
    """Starts a guardrail draft in status proposed."""
    return GuardrailDraft(
        code=code,
        title=title,
        grace_days=0,
        minimum=0.0,
        job_id="",
        label="",
        weight=0.0,
        pinned=False,
        status=GuardrailDraftStatus.PROPOSED,
    )


class GuardrailDraftAdjuster(Protocol):
    """One step of the guardrail draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailDraft, value: float) -> float: ...


@dataclass
class PercentGuardrailDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGuardrailDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailDraftMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: GuardrailDraft, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredGuardrailDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleGuardrailDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GuardrailDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGuardrailDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GuardrailDraftEngine:
    """Runs the guardrail draft steps in order and keeps a trace of each."""

    steps: list[GuardrailDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GuardrailDraft) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GuardrailDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_guardrail_draft_engine(flags: Registry) -> GuardrailDraftEngine:
    return GuardrailDraftEngine(
        steps=[PercentGuardrailDraftAdjuster(percent=-21.0), FlaggedGuardrailDraftAdjuster(flags=flags, flag="guardrail-draft-primary", percent=-1.5), GuardrailDraftMinimumOffsetAdjuster(weight=0.5), TieredGuardrailDraftAdjuster(bounds=[8316.0, 8698.0], rates=[0.85, 0.81]), TitleGuardrailDraftAdjuster(factors={"west": 0.82, "retail": 1.1}), RoundingGuardrailDraftAdjuster(step=0.05)],
        trace=[],
        floor=1.2,
        ceiling=35693.0,
    )


def guardrail_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_guardrail_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_metric_checkpoints_for_draft(items: list[MetricCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_guardrail_drafts_from_checkpoint(items: list[MetricCheckpoint]) -> list[GuardrailDraft]:
    out: list[GuardrailDraft] = []
    for item in items:
        derived = new_guardrail_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_guardrail_draft(item: GuardrailDraft) -> str:
    return normalize_metric_checkpoint_code(item.code)
