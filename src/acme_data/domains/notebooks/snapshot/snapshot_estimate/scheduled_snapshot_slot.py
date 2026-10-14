"""Scheduled snapshot slots: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_group.default_notebook_group import DefaultNotebookGroup
from acme_data.domains.notebooks.notebook.notebook_group.notebook_milestone import classify_notebook_milestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledSnapshotSlotStatus(StrEnum):
    """Where a scheduled snapshot slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledSnapshotSlot:
    """The record of a scheduled snapshot slot and its current status."""

    code: str
    label: str
    weight: float
    score: float
    feature_name: str
    threshold: float
    discount: float
    sequence: int
    status: ScheduledSnapshotSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSnapshotSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSnapshotSlotStatus) -> bool:
        match self.status:
            case ScheduledSnapshotSlotStatus.CREATED:
                match next_:
                    case ScheduledSnapshotSlotStatus.PUBLISHED:
                        return True
                return False
            case ScheduledSnapshotSlotStatus.VALIDATED:
                return next_ == ScheduledSnapshotSlotStatus.PUBLISHED or next_ == ScheduledSnapshotSlotStatus.RETIRED
            case ScheduledSnapshotSlotStatus.PUBLISHED:
                match next_:
                    case ScheduledSnapshotSlotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledSnapshotSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled snapshot slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled snapshot slot'} {self.code}"

    def projected_total(self) -> float:
        return round(self.weight * self.discount, 2)

    def copy(self) -> ScheduledSnapshotSlot:
        return ScheduledSnapshotSlot(
            code=self.code,
            label=self.label,
            weight=self.weight,
            score=self.score,
            feature_name=self.feature_name,
            threshold=self.threshold,
            discount=self.discount,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_snapshot_slot(code: str, label: str) -> ScheduledSnapshotSlot:
    """Starts a scheduled snapshot slot in status created."""
    return ScheduledSnapshotSlot(
        code=code,
        label=label,
        weight=0.0,
        score=0.0,
        feature_name="",
        threshold=0.0,
        discount=0.0,
        sequence=0,
        status=ScheduledSnapshotSlotStatus.CREATED,
    )


class ScheduledSnapshotSlotRule(Protocol):
    """A rule a scheduled snapshot slot must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSnapshotSlot) -> list[str]: ...


@dataclass
class ScheduledSnapshotSlotRequiredCodeRule:
    message: str

    def check(self, item: ScheduledSnapshotSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSnapshotSlotLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledSnapshotSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSnapshotSlotWeightRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledSnapshotSlot) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ScheduledSnapshotSlotThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledSnapshotSlot) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ScheduledSnapshotSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledSnapshotSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class ScheduledSnapshotSlotValidator:
    """Runs every rule of a scheduled snapshot slot."""

    rules: list[ScheduledSnapshotSlotRule]

    def validate(self, item: ScheduledSnapshotSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledSnapshotSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSnapshotSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_snapshot_slot_validator() -> ScheduledSnapshotSlotValidator:
    return ScheduledSnapshotSlotValidator(
        rules=[ScheduledSnapshotSlotRequiredCodeRule(message="scheduled snapshot slot needs a value"), ScheduledSnapshotSlotLabelLengthRule(max_length=86400), ScheduledSnapshotSlotWeightRangeRule(min=3.3, max=4181.5), ScheduledSnapshotSlotThresholdRangeRule(min=1.2, max=2181.8), ScheduledSnapshotSlotAllowedCodeRule(allowed=["tiered"])],
    )


class ScheduledSnapshotSlotStore(Protocol):
    """Keeps scheduled snapshot slots by code."""

    def find(self, code: str) -> ScheduledSnapshotSlot | None: ...

    def save(self, item: ScheduledSnapshotSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSnapshotSlot]: ...


@dataclass
class MemoryScheduledSnapshotSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSnapshotSlot]
    order: list[str]

    def find(self, code: str) -> ScheduledSnapshotSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSnapshotSlot) -> None:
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

    def list(self) -> list[ScheduledSnapshotSlot]:
        out: list[ScheduledSnapshotSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_snapshot_slot_store() -> ScheduledSnapshotSlotStore:
    return MemoryScheduledSnapshotSlotStore(items={}, order=[])


@dataclass
class CachedScheduledSnapshotSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSnapshotSlotStore
    entries: dict[str, ScheduledSnapshotSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSnapshotSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSnapshotSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSnapshotSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSnapshotSlot]:
        return self.inner.list()


def new_cached_scheduled_snapshot_slot_store(
    inner: MemoryScheduledSnapshotSlotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSnapshotSlotStore:
    return CachedScheduledSnapshotSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSnapshotSlotQuery:
    """Selects scheduled snapshot slots. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSnapshotSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSnapshotSlot]) -> list[ScheduledSnapshotSlot]:
        matched: list[ScheduledSnapshotSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_snapshot_slots(
    store: ScheduledSnapshotSlotStore,
    query: ScheduledSnapshotSlotQuery,
) -> list[ScheduledSnapshotSlot]:
    return query.apply(store.list())


class ScheduledSnapshotSlotStep(Protocol):
    """One step of the scheduled snapshot slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSnapshotSlot, value: float) -> float: ...


@dataclass
class FlaggedScheduledSnapshotSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledSnapshotSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledSnapshotSlotDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: ScheduledSnapshotSlot, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class MinimumScheduledSnapshotSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledSnapshotSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingScheduledSnapshotSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledSnapshotSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelScheduledSnapshotSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledSnapshotSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduledSnapshotSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledSnapshotSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledSnapshotSlotEngine:
    """Runs the scheduled snapshot slot steps in order and keeps a trace of each."""

    steps: list[ScheduledSnapshotSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledSnapshotSlot) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[ScheduledSnapshotSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_snapshot_slot_engine(flags: Registry) -> ScheduledSnapshotSlotEngine:
    return ScheduledSnapshotSlotEngine(
        steps=[FlaggedScheduledSnapshotSlotAdjuster(flags=flags, flag="scheduled-snapshot-slot-primary", percent=1.8), ScheduledSnapshotSlotDiscountOffsetAdjuster(weight=0.39), MinimumScheduledSnapshotSlotAdjuster(minimum=32.5), RoundingScheduledSnapshotSlotAdjuster(step=0.25), LabelScheduledSnapshotSlotAdjuster(factors={"west": 0.94, "south": 0.97}), CapScheduledSnapshotSlotAdjuster(cap=28822.0)],
        trace=[],
        floor=0.6,
        ceiling=62710.5,
    )


@dataclass
class ScheduledSnapshotSlotView:
    """How screens and exports show a scheduled snapshot slot."""

    code_text: str
    label: str
    weight: str
    score: str
    feature_name_text: str
    threshold_text: str
    discount: str
    sequence: str
    status_label: str


def to_scheduled_snapshot_slot_view(item: ScheduledSnapshotSlot) -> ScheduledSnapshotSlotView:
    return ScheduledSnapshotSlotView(
        code_text=item.code,
        label=item.label,
        weight=format(item.weight, ".2f"),
        score=format(item.score, ".2f"),
        feature_name_text=item.feature_name,
        threshold_text=format(item.threshold, ".2f"),
        discount=format(item.discount, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_snapshot_slot_views(items: list[ScheduledSnapshotSlot]) -> list[ScheduledSnapshotSlotView]:
    views: list[ScheduledSnapshotSlotView] = []
    for item in items:
        views.append(to_scheduled_snapshot_slot_view(item))
    return views


def sum_scheduled_snapshot_slot_view(view: ScheduledSnapshotSlotView) -> float:
    parsed_weight = float(view.weight)
    parsed_score = float(view.score)
    parsed_threshold = float(view.threshold_text)
    return parsed_weight + parsed_score + parsed_threshold


@dataclass
class ScheduledSnapshotSlotReport:
    """Totals of scheduled snapshot slots by label."""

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


def build_scheduled_snapshot_slot_report(
    title: str,
    items: list[ScheduledSnapshotSlot],
    clock: Clock,
) -> ScheduledSnapshotSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledSnapshotSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledSnapshotSlotWorkflow:
    """Moves scheduled snapshot slots through their life cycle and keeps a journal of what it did."""

    store: ScheduledSnapshotSlotStore
    validator: ScheduledSnapshotSlotValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledSnapshotSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledSnapshotSlotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledSnapshotSlotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot slot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_scheduled_snapshot_slot_workflow(
    store: ScheduledSnapshotSlotStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledSnapshotSlotWorkflow:
    return ScheduledSnapshotSlotWorkflow(
        store=store,
        validator=default_scheduled_snapshot_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_snapshot_slot_engine(flags),
    )


def classify_scheduled_snapshot_slot(score: float) -> str:
    """Names the band a scheduled snapshot slot score falls in."""
    if score < 7.2:
        return "low"
    if score < 14.1:
        return "critical"
    return "medium"


def scheduled_snapshot_slot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_scheduled_snapshot_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-snapshot-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_snapshot_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_default_notebook_groups_for_slot(items: list[DefaultNotebookGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_scheduled_snapshot_slots_from_group(items: list[DefaultNotebookGroup]) -> list[ScheduledSnapshotSlot]:
    out: list[ScheduledSnapshotSlot] = []
    for item in items:
        derived = new_scheduled_snapshot_slot(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_scheduled_snapshot_slot(item: ScheduledSnapshotSlot) -> str:
    return classify_notebook_milestone(item.projected_total())
