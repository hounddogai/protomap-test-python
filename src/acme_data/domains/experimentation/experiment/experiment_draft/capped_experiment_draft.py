"""Capped experiment drafts: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedExperimentDraftStatus(StrEnum):
    """Where a capped experiment draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedExperimentDraft:
    """A capped experiment draft as the experiment team keeps it."""

    code: str
    label: str
    maximum: float
    expires_at: int
    summary: str
    channel: str
    score: float
    status: CappedExperimentDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExperimentDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedExperimentDraftStatus) -> bool:
        match self.status:
            case CappedExperimentDraftStatus.PROPOSED:
                return next_ == CappedExperimentDraftStatus.APPROVED or next_ == CappedExperimentDraftStatus.REJECTED
            case CappedExperimentDraftStatus.APPROVED:
                match next_:
                    case CappedExperimentDraftStatus.REJECTED | CappedExperimentDraftStatus.WITHDRAWN:
                        return True
                return False
            case CappedExperimentDraftStatus.REJECTED:
                return next_ == CappedExperimentDraftStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedExperimentDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped experiment draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'capped experiment draft'} {self.code}"

    def projected_value(self) -> float:
        return round(self.score - float(self.expires_at), 2)

    def copy(self) -> CappedExperimentDraft:
        return CappedExperimentDraft(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            expires_at=self.expires_at,
            summary=self.summary,
            channel=self.channel,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_experiment_draft(code: str, label: str) -> CappedExperimentDraft:
    """Starts a capped experiment draft in status proposed."""
    return CappedExperimentDraft(
        code=code,
        label=label,
        maximum=0.0,
        expires_at=0,
        summary="",
        channel="",
        score=0.0,
        status=CappedExperimentDraftStatus.PROPOSED,
    )


class CappedExperimentDraftRule(Protocol):
    """A rule a capped experiment draft must pass. Check returns its problems, or none."""

    def check(self, item: CappedExperimentDraft) -> list[str]: ...


@dataclass
class CappedExperimentDraftCodeLengthRule:
    max_length: int

    def check(self, item: CappedExperimentDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedExperimentDraftAllowedChannelRule:
    allowed: list[str]

    def check(self, item: CappedExperimentDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is above maximum"]
        return []


@dataclass
class CappedExperimentDraftMaximumRangeRule:
    min: float
    max: float

    def check(self, item: CappedExperimentDraft) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class CappedExperimentDraftSummaryLengthRule:
    max_length: int

    def check(self, item: CappedExperimentDraft) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedExperimentDraftRequiredCodeRule:
    message: str

    def check(self, item: CappedExperimentDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExperimentDraftValidator:
    """Runs every rule of a capped experiment draft."""

    rules: list[CappedExperimentDraftRule]

    def validate(self, item: CappedExperimentDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedExperimentDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExperimentDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_experiment_draft_validator() -> CappedExperimentDraftValidator:
    return CappedExperimentDraftValidator(
        rules=[CappedExperimentDraftCodeLengthRule(max_length=120), CappedExperimentDraftAllowedChannelRule(allowed=["adaptive"]), CappedExperimentDraftMaximumRangeRule(min=3.9, max=3912.2), CappedExperimentDraftSummaryLengthRule(max_length=32), CappedExperimentDraftRequiredCodeRule(message="capped experiment draft needs a value")],
    )


class CappedExperimentDraftStore(Protocol):
    """Keeps capped experiment drafts by code."""

    def find(self, code: str) -> CappedExperimentDraft | None: ...

    def save(self, item: CappedExperimentDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExperimentDraft]: ...


@dataclass
class MemoryCappedExperimentDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExperimentDraft]
    order: list[str]

    def find(self, code: str) -> CappedExperimentDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExperimentDraft) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[CappedExperimentDraft]:
        out: list[CappedExperimentDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_experiment_draft_store() -> CappedExperimentDraftStore:
    return MemoryCappedExperimentDraftStore(items={}, order=[])


@dataclass
class CachedCappedExperimentDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExperimentDraftStore
    entries: dict[str, CappedExperimentDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExperimentDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExperimentDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExperimentDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExperimentDraft]:
        return self.inner.list()


def new_cached_capped_experiment_draft_store(
    inner: MemoryCappedExperimentDraftStore,
    ttl: int,
    clock: Clock,
) -> CappedExperimentDraftStore:
    return CachedCappedExperimentDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExperimentDraftQuery:
    """Selects capped experiment drafts. Empty fields match all."""

    channel: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExperimentDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExperimentDraft]) -> list[CappedExperimentDraft]:
        matched: list[CappedExperimentDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_experiment_drafts(
    store: CappedExperimentDraftStore,
    query: CappedExperimentDraftQuery,
) -> list[CappedExperimentDraft]:
    return query.apply(store.list())


class CappedExperimentDraftFactor(Protocol):
    """One step of the capped experiment draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedExperimentDraft, value: float) -> float: ...


@dataclass
class RoundingCappedExperimentDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedExperimentDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCappedExperimentDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedExperimentDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelCappedExperimentDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CappedExperimentDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCappedExperimentDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedExperimentDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCappedExperimentDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedExperimentDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedExperimentDraftEngine:
    """Runs the capped experiment draft steps in order and keeps a trace of each."""

    steps: list[CappedExperimentDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedExperimentDraft) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedExperimentDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_experiment_draft_engine() -> CappedExperimentDraftEngine:
    return CappedExperimentDraftEngine(
        steps=[RoundingCappedExperimentDraftAdjuster(step=0.05), TieredCappedExperimentDraftAdjuster(bounds=[1131.0, 2555.0], rates=[1.18, 0.83]), ChannelCappedExperimentDraftAdjuster(factors={"north": 1.25}), CapCappedExperimentDraftAdjuster(cap=22341.0), MinimumCappedExperimentDraftAdjuster(minimum=39.7)],
        trace=[],
        floor=0.3,
        ceiling=70839.4,
    )


@dataclass
class CappedExperimentDraftView:
    """How screens and exports show a capped experiment draft."""

    code: str
    label: str
    maximum: str
    expires_at: str
    summary: str
    channel: str
    score: str
    status_label: str


def to_capped_experiment_draft_view(item: CappedExperimentDraft) -> CappedExperimentDraftView:
    return CappedExperimentDraftView(
        code=item.code,
        label=item.label,
        maximum=format(item.maximum, ".2f"),
        expires_at=str(item.expires_at),
        summary=item.summary,
        channel=item.channel,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_experiment_draft_views(items: list[CappedExperimentDraft]) -> list[CappedExperimentDraftView]:
    views: list[CappedExperimentDraftView] = []
    for item in items:
        views.append(to_capped_experiment_draft_view(item))
    return views


def sum_capped_experiment_draft_view(view: CappedExperimentDraftView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_expires_at = int(view.expires_at)
    parsed_score = float(view.score)
    return parsed_maximum + float(parsed_expires_at) + parsed_score


@dataclass
class CappedExperimentDraftReport:
    """Totals of capped experiment drafts by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_capped_experiment_draft_report(
    title: str,
    items: list[CappedExperimentDraft],
    clock: Clock,
) -> CappedExperimentDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedExperimentDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_capped_experiment_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_experiment_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31654.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31654.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_experiment_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def capped_experiment_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
