"""Batched notebook groups: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedNotebookGroupStatus(StrEnum):
    """Where a batched notebook group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedNotebookGroup:
    """The record of a batched notebook group and its current status."""

    code: str
    label: str
    checksum: str
    sample_rate: float
    batch_size: int
    retries: int
    currency: str
    job_id: str
    phone: str
    title: str
    status: BatchedNotebookGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedNotebookGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedNotebookGroupStatus) -> bool:
        match self.status:
            case BatchedNotebookGroupStatus.IDLE:
                return next_ == BatchedNotebookGroupStatus.READY or next_ == BatchedNotebookGroupStatus.STOPPED
            case BatchedNotebookGroupStatus.WARMING:
                match next_:
                    case BatchedNotebookGroupStatus.READY:
                        return True
                return False
            case BatchedNotebookGroupStatus.READY:
                return next_ == BatchedNotebookGroupStatus.DRAINING
            case BatchedNotebookGroupStatus.DRAINING:
                match next_:
                    case BatchedNotebookGroupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedNotebookGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched notebook group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(self.sample_rate - float(self.batch_size), 2)

    def copy(self) -> BatchedNotebookGroup:
        return BatchedNotebookGroup(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            retries=self.retries,
            currency=self.currency,
            job_id=self.job_id,
            phone=self.phone,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_notebook_group(code: str, label: str) -> BatchedNotebookGroup:
    """Starts a batched notebook group in status idle."""
    return BatchedNotebookGroup(
        code=code,
        label=label,
        checksum="",
        sample_rate=0.0,
        batch_size=0,
        retries=0,
        currency="",
        job_id="",
        phone="",
        title="",
        status=BatchedNotebookGroupStatus.IDLE,
    )


class BatchedNotebookGroupStep(Protocol):
    """One step of the batched notebook group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedNotebookGroup, value: float) -> float: ...


@dataclass
class FlaggedBatchedNotebookGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedNotebookGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedNotebookGroupRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: BatchedNotebookGroup, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class RoundingBatchedNotebookGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedNotebookGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedNotebookGroupEngine:
    """Runs the batched notebook group steps in order and keeps a trace of each."""

    steps: list[BatchedNotebookGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedNotebookGroup) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedNotebookGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_notebook_group_engine(flags: Registry) -> BatchedNotebookGroupEngine:
    return BatchedNotebookGroupEngine(
        steps=[FlaggedBatchedNotebookGroupAdjuster(flags=flags, flag="batched-notebook-group-fallback", percent=-6.2), BatchedNotebookGroupRetriesOffsetAdjuster(weight=1.54), RoundingBatchedNotebookGroupAdjuster(step=0.1)],
        trace=[],
        floor=2.4,
        ceiling=89677.1,
    )


@dataclass
class BatchedNotebookGroupView:
    """How screens and exports show a batched notebook group."""

    code_text: str
    label_text: str
    checksum: str
    sample_rate: str
    batch_size: str
    retries: str
    currency: str
    job_id_text: str
    phone_text: str
    title: str
    status_label: str


def to_batched_notebook_group_view(item: BatchedNotebookGroup) -> BatchedNotebookGroupView:
    return BatchedNotebookGroupView(
        code_text=truncate(item.code, 80),
        label_text=truncate(item.label, 40),
        checksum=item.checksum,
        sample_rate=format(item.sample_rate, ".2f"),
        batch_size=str(item.batch_size),
        retries=str(item.retries),
        currency=truncate(item.currency, 80),
        job_id_text=item.job_id,
        phone_text=item.phone,
        title=truncate(item.title, 80),
        status_label=f"{item.status}".upper(),
    )


def to_batched_notebook_group_views(items: list[BatchedNotebookGroup]) -> list[BatchedNotebookGroupView]:
    views: list[BatchedNotebookGroupView] = []
    for item in items:
        views.append(to_batched_notebook_group_view(item))
    return views


def sum_batched_notebook_group_view(view: BatchedNotebookGroupView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_batch_size = int(view.batch_size)
    parsed_retries = int(view.retries)
    return parsed_sample_rate + float(parsed_batch_size) + float(parsed_retries)


def probe_batched_notebook_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-notebook-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_notebook_group_code(code: str) -> str:
    """Puts a batched notebook group code in its canonical BNG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BNG-"):
        return clean
    return f"BNG-{clean.replace(' ', '-')}"


def merge_batched_notebook_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
