"""View schedules: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewScheduleStatus(StrEnum):
    """Where a view schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ViewSchedule:
    """The record of a view schedule and its current status."""

    code: str
    name: str
    title: str
    checksum: str
    category: str
    watermark: int
    pinned: bool
    ratio: float
    ceiling: float
    owner_id: str
    status: ViewScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ViewScheduleStatus) -> bool:
        match self.status:
            case ViewScheduleStatus.PROPOSED:
                return next_ == ViewScheduleStatus.APPROVED or next_ == ViewScheduleStatus.REJECTED
            case ViewScheduleStatus.APPROVED:
                match next_:
                    case ViewScheduleStatus.REJECTED | ViewScheduleStatus.WITHDRAWN:
                        return True
                return False
            case ViewScheduleStatus.REJECTED:
                match next_:
                    case ViewScheduleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ViewScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.watermark) * self.ratio, 2)

    def copy(self) -> ViewSchedule:
        return ViewSchedule(
            code=self.code,
            name=self.name,
            title=self.title,
            checksum=self.checksum,
            category=self.category,
            watermark=self.watermark,
            pinned=self.pinned,
            ratio=self.ratio,
            ceiling=self.ceiling,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_view_schedule(code: str, name: str) -> ViewSchedule:
    """Starts a view schedule in status proposed."""
    return ViewSchedule(
        code=code,
        name=name,
        title="",
        checksum="",
        category="",
        watermark=0,
        pinned=False,
        ratio=0.0,
        ceiling=0.0,
        owner_id="",
        status=ViewScheduleStatus.PROPOSED,
    )


class ViewScheduleRule(Protocol):
    """A rule a view schedule must pass. Check returns its problems, or none."""

    def check(self, item: ViewSchedule) -> list[str]: ...


@dataclass
class ViewScheduleCodeLengthRule:
    max_length: int

    def check(self, item: ViewSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewScheduleRequiredTitleRule:
    message: str

    def check(self, item: ViewSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewScheduleRequiredCodeRule:
    message: str

    def check(self, item: ViewSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewScheduleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ViewSchedule) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class ViewScheduleRequiredNameRule:
    message: str

    def check(self, item: ViewSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewScheduleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ViewSchedule) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ViewScheduleValidator:
    """Runs every rule of a view schedule."""

    rules: list[ViewScheduleRule]

    def validate(self, item: ViewSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_schedule_validator() -> ViewScheduleValidator:
    return ViewScheduleValidator(
        rules=[ViewScheduleCodeLengthRule(max_length=120), ViewScheduleRequiredTitleRule(message="view schedule needs a value"), ViewScheduleRequiredCodeRule(message="view schedule needs an entry"), ViewScheduleWatermarkRangeRule(min=16, max=16), ViewScheduleRequiredNameRule(message="view schedule needs a value"), ViewScheduleCeilingRangeRule(min=6.2, max=1934.3)],
    )


class ViewScheduleStore(Protocol):
    """Keeps view schedules by code."""

    def find(self, code: str) -> ViewSchedule | None: ...

    def save(self, item: ViewSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewSchedule]: ...


@dataclass
class MemoryViewScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewSchedule]
    order: list[str]

    def find(self, code: str) -> ViewSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewSchedule) -> None:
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

    def list(self) -> list[ViewSchedule]:
        out: list[ViewSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_schedule_store() -> ViewScheduleStore:
    return MemoryViewScheduleStore(items={}, order=[])


@dataclass
class CachedViewScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewScheduleStore
    entries: dict[str, ViewSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewSchedule]:
        return self.inner.list()


def new_cached_view_schedule_store(inner: MemoryViewScheduleStore, ttl: int, clock: Clock) -> ViewScheduleStore:
    return CachedViewScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewScheduleQuery:
    """Selects view schedules. Empty fields match all."""

    category: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewSchedule]) -> list[ViewSchedule]:
        matched: list[ViewSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_schedules(store: ViewScheduleStore, query: ViewScheduleQuery) -> list[ViewSchedule]:
    return query.apply(store.list())


class ViewScheduleStep(Protocol):
    """One step of the view schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewSchedule, value: float) -> float: ...


@dataclass
class RoundingViewScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryViewScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ViewSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ViewScheduleCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: ViewSchedule, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class ViewScheduleEngine:
    """Runs the view schedule steps in order and keeps a trace of each."""

    steps: list[ViewScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ViewSchedule) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[ViewSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_view_schedule_engine() -> ViewScheduleEngine:
    return ViewScheduleEngine(
        steps=[RoundingViewScheduleAdjuster(step=5.0), CategoryViewScheduleAdjuster(factors={"east": 0.92, "central": 1.01, "online": 1.05}), ViewScheduleCeilingOffsetAdjuster(weight=0.03)],
        trace=[],
        floor=3.8,
        ceiling=14174.7,
    )


@dataclass
class ViewScheduleView:
    """How screens and exports show a view schedule."""

    code: str
    name: str
    title: str
    checksum: str
    category: str
    watermark: str
    pinned: str
    ratio: str
    ceiling_text: str
    owner_id: str
    status_label: str


def to_view_schedule_view(item: ViewSchedule) -> ViewScheduleView:
    return ViewScheduleView(
        code=item.code,
        name=item.name,
        title=truncate(item.title, 64),
        checksum=truncate(item.checksum, 64),
        category=truncate(item.category, 80),
        watermark=str(item.watermark),
        pinned=f"{item.pinned}",
        ratio=format(item.ratio, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        owner_id=truncate(item.owner_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_view_schedule_views(items: list[ViewSchedule]) -> list[ViewScheduleView]:
    views: list[ViewScheduleView] = []
    for item in items:
        views.append(to_view_schedule_view(item))
    return views


def sum_view_schedule_view(view: ViewScheduleView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_ratio = float(view.ratio)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_watermark) + parsed_ratio + parsed_ceiling


@dataclass
class ViewScheduleReport:
    """Totals of view schedules by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_view_schedule_report(title: str, items: list[ViewSchedule], clock: Clock) -> ViewScheduleReport:
    groups: dict[str, list[ViewSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ViewScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ViewScheduleWorkflow:
    """Moves view schedules through their life cycle and keeps a journal of what it did."""

    store: ViewScheduleStore
    validator: ViewScheduleValidator
    clock: Clock
    journal: list[str]
    engine: ViewScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewScheduleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewScheduleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view schedule {code} not found")
        result = self.engine.price(item)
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


def new_view_schedule_workflow(store: ViewScheduleStore, clock: Clock) -> ViewScheduleWorkflow:
    return ViewScheduleWorkflow(
        store=store,
        validator=default_view_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_view_schedule_engine(),
    )


def view_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def view_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63477.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63477.0:
            break
        spent += amount
        accepted += 1
    return accepted


def view_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_view_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
