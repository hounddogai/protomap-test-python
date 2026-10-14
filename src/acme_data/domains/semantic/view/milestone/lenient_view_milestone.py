"""Lenient view milestones: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientViewMilestoneStatus(StrEnum):
    """Where a lenient view milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientViewMilestone:
    """A lenient view milestone as the view team keeps it."""

    code: str
    label: str
    grace_days: int
    summary: str
    retries: int
    notes: str
    status: LenientViewMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientViewMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientViewMilestoneStatus) -> bool:
        match self.status:
            case LenientViewMilestoneStatus.PROPOSED:
                return next_ == LenientViewMilestoneStatus.REJECTED
            case LenientViewMilestoneStatus.APPROVED:
                match next_:
                    case LenientViewMilestoneStatus.REJECTED | LenientViewMilestoneStatus.WITHDRAWN:
                        return True
                return False
            case LenientViewMilestoneStatus.REJECTED:
                return next_ == LenientViewMilestoneStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientViewMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient view milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.retries) + float(self.grace_days), 2)

    def copy(self) -> LenientViewMilestone:
        return LenientViewMilestone(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            summary=self.summary,
            retries=self.retries,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_view_milestone(code: str, label: str) -> LenientViewMilestone:
    """Starts a lenient view milestone in status proposed."""
    return LenientViewMilestone(
        code=code,
        label=label,
        grace_days=0,
        summary="",
        retries=0,
        notes="",
        status=LenientViewMilestoneStatus.PROPOSED,
    )


class LenientViewMilestoneRule(Protocol):
    """A rule a lenient view milestone must pass. Check returns its problems, or none."""

    def check(self, item: LenientViewMilestone) -> list[str]: ...


@dataclass
class LenientViewMilestoneNotesLengthRule:
    max_length: int

    def check(self, item: LenientViewMilestone) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientViewMilestoneRequiredLabelRule:
    message: str

    def check(self, item: LenientViewMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientViewMilestoneAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LenientViewMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class LenientViewMilestoneRequiredNotesRule:
    message: str

    def check(self, item: LenientViewMilestone) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientViewMilestoneRequiredCodeRule:
    message: str

    def check(self, item: LenientViewMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientViewMilestoneRequiredSummaryRule:
    message: str

    def check(self, item: LenientViewMilestone) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientViewMilestoneValidator:
    """Runs every rule of a lenient view milestone."""

    rules: list[LenientViewMilestoneRule]

    def validate(self, item: LenientViewMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientViewMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientViewMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_view_milestone_validator() -> LenientViewMilestoneValidator:
    return LenientViewMilestoneValidator(
        rules=[LenientViewMilestoneNotesLengthRule(max_length=86400), LenientViewMilestoneRequiredLabelRule(message="lenient view milestone needs an entry"), LenientViewMilestoneAllowedLabelRule(allowed=["pending", "capped", "global"]), LenientViewMilestoneRequiredNotesRule(message="lenient view milestone needs this field"), LenientViewMilestoneRequiredCodeRule(message="lenient view milestone needs an entry"), LenientViewMilestoneRequiredSummaryRule(message="lenient view milestone needs a value")],
    )


class LenientViewMilestoneStore(Protocol):
    """Keeps lenient view milestones by code."""

    def find(self, code: str) -> LenientViewMilestone | None: ...

    def save(self, item: LenientViewMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientViewMilestone]: ...


@dataclass
class MemoryLenientViewMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientViewMilestone]
    order: list[str]

    def find(self, code: str) -> LenientViewMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientViewMilestone) -> None:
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

    def list(self) -> list[LenientViewMilestone]:
        out: list[LenientViewMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_view_milestone_store() -> LenientViewMilestoneStore:
    return MemoryLenientViewMilestoneStore(items={}, order=[])


@dataclass
class CachedLenientViewMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientViewMilestoneStore
    entries: dict[str, LenientViewMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientViewMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientViewMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientViewMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientViewMilestone]:
        return self.inner.list()


def new_cached_lenient_view_milestone_store(
    inner: MemoryLenientViewMilestoneStore,
    ttl: int,
    clock: Clock,
) -> LenientViewMilestoneStore:
    return CachedLenientViewMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientViewMilestoneQuery:
    """Selects lenient view milestones. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientViewMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientViewMilestone]) -> list[LenientViewMilestone]:
        matched: list[LenientViewMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_view_milestones(
    store: LenientViewMilestoneStore,
    query: LenientViewMilestoneQuery,
) -> list[LenientViewMilestone]:
    return query.apply(store.list())


class LenientViewMilestoneStep(Protocol):
    """One step of the lenient view milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientViewMilestone, value: float) -> float: ...


@dataclass
class FlaggedLenientViewMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientViewMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientViewMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientViewMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLenientViewMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientViewMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientViewMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientViewMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientViewMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientViewMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLenientViewMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientViewMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientViewMilestoneEngine:
    """Runs the lenient view milestone steps in order and keeps a trace of each."""

    steps: list[LenientViewMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientViewMilestone) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientViewMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_view_milestone_engine(flags: Registry) -> LenientViewMilestoneEngine:
    return LenientViewMilestoneEngine(
        steps=[FlaggedLenientViewMilestoneAdjuster(flags=flags, flag="lenient-view-milestone-manual", percent=8.9), CapLenientViewMilestoneAdjuster(cap=22106.0), RoundingLenientViewMilestoneAdjuster(step=0.25), MinimumLenientViewMilestoneAdjuster(minimum=31.4), TieredLenientViewMilestoneAdjuster(bounds=[427.0, 1763.0, 6361.0], rates=[1.05, 0.91, 0.97]), PercentLenientViewMilestoneAdjuster(percent=7.1)],
        trace=[],
        floor=1.4,
        ceiling=17449.0,
    )


@dataclass
class LenientViewMilestoneView:
    """How screens and exports show a lenient view milestone."""

    code: str
    label: str
    grace_days_text: str
    summary_text: str
    retries: str
    notes_text: str
    status_label: str


def to_lenient_view_milestone_view(item: LenientViewMilestone) -> LenientViewMilestoneView:
    return LenientViewMilestoneView(
        code=item.code,
        label=truncate(item.label, 64),
        grace_days_text=str(item.grace_days),
        summary_text=item.summary,
        retries=str(item.retries),
        notes_text=truncate(item.notes, 40),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_view_milestone_views(items: list[LenientViewMilestone]) -> list[LenientViewMilestoneView]:
    views: list[LenientViewMilestoneView] = []
    for item in items:
        views.append(to_lenient_view_milestone_view(item))
    return views


def sum_lenient_view_milestone_view(view: LenientViewMilestoneView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_retries = int(view.retries)
    return float(parsed_grace_days) + float(parsed_retries)


@dataclass
class LenientViewMilestoneReport:
    """Totals of lenient view milestones by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_lenient_view_milestone_report(
    title: str,
    items: list[LenientViewMilestone],
    clock: Clock,
) -> LenientViewMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientViewMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientViewMilestoneCoordinator:
    """Moves lenient view milestones through their life cycle and keeps a journal of what it did."""

    store: LenientViewMilestoneStore
    validator: LenientViewMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: LenientViewMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient view milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientViewMilestoneStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient view milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientViewMilestoneStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient view milestone {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_view_milestone_coordinator(
    store: LenientViewMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> LenientViewMilestoneCoordinator:
    return LenientViewMilestoneCoordinator(
        store=store,
        validator=default_lenient_view_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_view_milestone_engine(flags),
    )


def lenient_view_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_view_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_lenient_view_milestone(score: float) -> str:
    """Names the band a lenient view milestone score falls in."""
    if score < 16.3:
        return "elevated"
    if score < 19.7:
        return "high"
    if score < 36.3:
        return "low"
    return "watch"


def lenient_view_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76318.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76318.0:
            break
        spent += amount
        accepted += 1
    return accepted
