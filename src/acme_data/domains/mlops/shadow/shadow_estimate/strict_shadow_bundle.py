"""Strict shadow bundles: the record, its calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.ledger.shadow_batch import ShadowBatch, shadow_batch_bucket
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StrictShadowBundleStatus(StrEnum):
    """Where a strict shadow bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictShadowBundle:
    """The record of a strict shadow bundle and its current status."""

    code: str
    title: str
    model_id: str
    column: str
    schema_version: int
    dataset_id: str
    locale: str
    name: str
    status: StrictShadowBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictShadowBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictShadowBundleStatus) -> bool:
        match self.status:
            case StrictShadowBundleStatus.NEW:
                return next_ == StrictShadowBundleStatus.DONE
            case StrictShadowBundleStatus.QUEUED:
                return next_ == StrictShadowBundleStatus.RUNNING
            case StrictShadowBundleStatus.RUNNING:
                match next_:
                    case StrictShadowBundleStatus.DONE | StrictShadowBundleStatus.FAILED:
                        return True
                return False
            case StrictShadowBundleStatus.DONE:
                return next_ == StrictShadowBundleStatus.FAILED
        return False

    def move_to(self, next_: StrictShadowBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict shadow bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> StrictShadowBundle:
        return StrictShadowBundle(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            column=self.column,
            schema_version=self.schema_version,
            dataset_id=self.dataset_id,
            locale=self.locale,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_shadow_bundle(code: str, title: str) -> StrictShadowBundle:
    """Starts a strict shadow bundle in status new."""
    return StrictShadowBundle(
        code=code,
        title=title,
        model_id="",
        column="",
        schema_version=0,
        dataset_id="",
        locale="",
        name="",
        status=StrictShadowBundleStatus.NEW,
    )


class StrictShadowBundleFactor(Protocol):
    """One step of the strict shadow bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictShadowBundle, value: float) -> float: ...


@dataclass
class LocaleStrictShadowBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: StrictShadowBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStrictShadowBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictShadowBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictShadowBundleSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: StrictShadowBundle, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MinimumStrictShadowBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictShadowBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictShadowBundleEngine:
    """Runs the strict shadow bundle steps in order and keeps a trace of each."""

    steps: list[StrictShadowBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictShadowBundle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictShadowBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_shadow_bundle_engine() -> StrictShadowBundleEngine:
    return StrictShadowBundleEngine(
        steps=[LocaleStrictShadowBundleAdjuster(factors={"online": 0.97, "south": 0.75, "central": 1.04}), CapStrictShadowBundleAdjuster(cap=4932.0), StrictShadowBundleSchemaVersionOffsetAdjuster(weight=0.6), MinimumStrictShadowBundleAdjuster(minimum=0.8)],
        trace=[],
        floor=0.1,
        ceiling=45473.1,
    )


@dataclass
class StrictShadowBundleView:
    """How screens and exports show a strict shadow bundle."""

    code: str
    title: str
    model_id: str
    column: str
    schema_version: str
    dataset_id: str
    locale_text: str
    name_text: str
    status_label: str


def to_strict_shadow_bundle_view(item: StrictShadowBundle) -> StrictShadowBundleView:
    return StrictShadowBundleView(
        code=item.code,
        title=truncate(item.title, 64),
        model_id=item.model_id,
        column=item.column,
        schema_version=str(item.schema_version),
        dataset_id=truncate(item.dataset_id, 120),
        locale_text=truncate(item.locale, 80),
        name_text=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_strict_shadow_bundle_views(items: list[StrictShadowBundle]) -> list[StrictShadowBundleView]:
    views: list[StrictShadowBundleView] = []
    for item in items:
        views.append(to_strict_shadow_bundle_view(item))
    return views


def sum_strict_shadow_bundle_view(view: StrictShadowBundleView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


def strict_shadow_bundle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def strict_shadow_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32571.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32571.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_shadow_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_strict_shadow_bundle_code(code: str) -> str:
    """Puts a strict shadow bundle code in its canonical SSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSB-"):
        return clean
    return f"SSB-{clean.replace(' ', '-')}"


def summarize_shadow_batches_for_bundle(items: list[ShadowBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_strict_shadow_bundles_from_batch(items: list[ShadowBatch]) -> list[StrictShadowBundle]:
    out: list[StrictShadowBundle] = []
    for item in items:
        derived = new_strict_shadow_bundle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_strict_shadow_bundle(item: StrictShadowBundle) -> str:
    return shadow_batch_bucket(item.measured_value())
