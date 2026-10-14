"""Tag policy schedules: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicyScheduleStatus(StrEnum):
    """Where a tag policy schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TagPolicySchedule:
    """The record of a tag policy schedule and its current status."""

    code: str
    label: str
    drift: float
    rate: float
    schema_version: int
    dataset_id: str
    freshness_hours: int
    channel: str
    budget: float
    row_count: int
    status: TagPolicyScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyScheduleStatus) -> bool:
        match self.status:
            case TagPolicyScheduleStatus.CREATED:
                return next_ == TagPolicyScheduleStatus.PUBLISHED
            case TagPolicyScheduleStatus.VALIDATED:
                return next_ == TagPolicyScheduleStatus.PUBLISHED or next_ == TagPolicyScheduleStatus.RETIRED
            case TagPolicyScheduleStatus.PUBLISHED:
                match next_:
                    case TagPolicyScheduleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_load(self) -> float:
        return round(self.budget * float(self.schema_version), 2)

    def copy(self) -> TagPolicySchedule:
        return TagPolicySchedule(
            code=self.code,
            label=self.label,
            drift=self.drift,
            rate=self.rate,
            schema_version=self.schema_version,
            dataset_id=self.dataset_id,
            freshness_hours=self.freshness_hours,
            channel=self.channel,
            budget=self.budget,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tag_policy_schedule(code: str, label: str) -> TagPolicySchedule:
    """Starts a tag policy schedule in status created."""
    return TagPolicySchedule(
        code=code,
        label=label,
        drift=0.0,
        rate=0.0,
        schema_version=0,
        dataset_id="",
        freshness_hours=0,
        channel="",
        budget=0.0,
        row_count=0,
        status=TagPolicyScheduleStatus.CREATED,
    )


class TagPolicyScheduleRule(Protocol):
    """A rule a tag policy schedule must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicySchedule) -> list[str]: ...


@dataclass
class TagPolicyScheduleDatasetIdLengthRule:
    max_length: int

    def check(self, item: TagPolicySchedule) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyScheduleCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicySchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyScheduleCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicySchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyScheduleAllowedChannelRule:
    allowed: list[str]

    def check(self, item: TagPolicySchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is too long"]
        return []


@dataclass
class TagPolicyScheduleValidator:
    """Runs every rule of a tag policy schedule."""

    rules: list[TagPolicyScheduleRule]

    def validate(self, item: TagPolicySchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicySchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicySchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_schedule_validator() -> TagPolicyScheduleValidator:
    return TagPolicyScheduleValidator(
        rules=[TagPolicyScheduleDatasetIdLengthRule(max_length=1000), TagPolicyScheduleCodeLengthRule(max_length=86400), TagPolicyScheduleCodePrefixRule(prefix="Q"), TagPolicyScheduleAllowedChannelRule(allowed=["primary", "pending", "manual"])],
    )


class TagPolicyScheduleStore(Protocol):
    """Keeps tag policy schedules by code."""

    def find(self, code: str) -> TagPolicySchedule | None: ...

    def save(self, item: TagPolicySchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicySchedule]: ...


@dataclass
class MemoryTagPolicyScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicySchedule]
    order: list[str]

    def find(self, code: str) -> TagPolicySchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicySchedule) -> None:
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

    def list(self) -> list[TagPolicySchedule]:
        out: list[TagPolicySchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_schedule_store() -> TagPolicyScheduleStore:
    return MemoryTagPolicyScheduleStore(items={}, order=[])


@dataclass
class CachedTagPolicyScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyScheduleStore
    entries: dict[str, TagPolicySchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicySchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicySchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicySchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicySchedule]:
        return self.inner.list()


def new_cached_tag_policy_schedule_store(
    inner: MemoryTagPolicyScheduleStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyScheduleStore:
    return CachedTagPolicyScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyScheduleQuery:
    """Selects tag policy schedules. Empty fields match all."""

    channel: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicySchedule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicySchedule]) -> list[TagPolicySchedule]:
        matched: list[TagPolicySchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_schedules(
    store: TagPolicyScheduleStore,
    query: TagPolicyScheduleQuery,
) -> list[TagPolicySchedule]:
    return query.apply(store.list())


class TagPolicyScheduleModifier(Protocol):
    """One step of the tag policy schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicySchedule, value: float) -> float: ...


@dataclass
class TagPolicyScheduleBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: TagPolicySchedule, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class RoundingTagPolicyScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TagPolicySchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTagPolicyScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicySchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TagPolicyScheduleEngine:
    """Runs the tag policy schedule steps in order and keeps a trace of each."""

    steps: list[TagPolicyScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TagPolicySchedule) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicySchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tag_policy_schedule_engine() -> TagPolicyScheduleEngine:
    return TagPolicyScheduleEngine(
        steps=[TagPolicyScheduleBudgetOffsetAdjuster(weight=0.13), RoundingTagPolicyScheduleAdjuster(step=0.05), CapTagPolicyScheduleAdjuster(cap=3301.0)],
        trace=[],
        floor=0.1,
        ceiling=5773.1,
    )


@dataclass
class TagPolicyScheduleView:
    """How screens and exports show a tag policy schedule."""

    code: str
    label: str
    drift_text: str
    rate: str
    schema_version: str
    dataset_id_text: str
    freshness_hours: str
    channel_text: str
    budget: str
    row_count: str
    status_label: str


def to_tag_policy_schedule_view(item: TagPolicySchedule) -> TagPolicyScheduleView:
    return TagPolicyScheduleView(
        code=item.code,
        label=item.label,
        drift_text=format(item.drift, ".2f"),
        rate=format(item.rate, ".2f"),
        schema_version=str(item.schema_version),
        dataset_id_text=truncate(item.dataset_id, 40),
        freshness_hours=str(item.freshness_hours),
        channel_text=item.channel,
        budget=format(item.budget, ".2f"),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_schedule_views(items: list[TagPolicySchedule]) -> list[TagPolicyScheduleView]:
    views: list[TagPolicyScheduleView] = []
    for item in items:
        views.append(to_tag_policy_schedule_view(item))
    return views


def sum_tag_policy_schedule_view(view: TagPolicyScheduleView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_rate = float(view.rate)
    parsed_schema_version = int(view.schema_version)
    return parsed_drift + parsed_rate + float(parsed_schema_version)


@dataclass
class TagPolicyScheduleReport:
    """Totals of tag policy schedules by channel."""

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


def build_tag_policy_schedule_report(
    title: str,
    items: list[TagPolicySchedule],
    clock: Clock,
) -> TagPolicyScheduleReport:
    groups: dict[str, list[TagPolicySchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TagPolicySchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return TagPolicyScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TagPolicyScheduleCoordinator:
    """Moves tag policy schedules through their life cycle and keeps a journal of what it did."""

    store: TagPolicyScheduleStore
    validator: TagPolicyScheduleValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyScheduleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyScheduleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy schedule {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_tag_policy_schedule_coordinator(
    store: TagPolicyScheduleStore,
    clock: Clock,
) -> TagPolicyScheduleCoordinator:
    return TagPolicyScheduleCoordinator(
        store=store,
        validator=default_tag_policy_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_schedule_engine(),
    )


def classify_tag_policy_schedule(score: float) -> str:
    """Names the band a tag policy schedule score falls in."""
    if score < 8.5:
        return "high"
    if score < 67.5:
        return "critical"
    if score < 75.9:
        return "ok"
    return "low"


def tag_policy_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 181.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 181.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tag_policy_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tag_policy_schedule_code(code: str) -> str:
    """Puts a tag policy schedule code in its canonical TPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPS-"):
        return clean
    return f"TPS-{clean.replace(' ', '-')}"
