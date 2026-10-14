"""Schedule templates: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduleTemplateStatus(StrEnum):
    """Where a schedule template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduleTemplate:
    """One schedule template, with what the planners need to act on it."""

    code: str
    title: str
    version: int
    owner_id: str
    reviewer: str
    archived: bool
    sequence: int
    job_id: str
    channel: str
    checksum: str
    status: ScheduleTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduleTemplateStatus) -> bool:
        match self.status:
            case ScheduleTemplateStatus.REQUESTED:
                return next_ == ScheduleTemplateStatus.GRANTED
            case ScheduleTemplateStatus.GRANTED:
                return next_ == ScheduleTemplateStatus.EXPIRED
            case ScheduleTemplateStatus.REVOKED:
                match next_:
                    case ScheduleTemplateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_value(self) -> float:
        return round(float(self.sequence) + float(self.version), 2)

    def copy(self) -> ScheduleTemplate:
        return ScheduleTemplate(
            code=self.code,
            title=self.title,
            version=self.version,
            owner_id=self.owner_id,
            reviewer=self.reviewer,
            archived=self.archived,
            sequence=self.sequence,
            job_id=self.job_id,
            channel=self.channel,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_schedule_template(code: str, title: str) -> ScheduleTemplate:
    """Starts a schedule template in status requested."""
    return ScheduleTemplate(
        code=code,
        title=title,
        version=0,
        owner_id="",
        reviewer="",
        archived=False,
        sequence=0,
        job_id="",
        channel="",
        checksum="",
        status=ScheduleTemplateStatus.REQUESTED,
    )


class ScheduleTemplateRule(Protocol):
    """A rule a schedule template must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleTemplate) -> list[str]: ...


@dataclass
class ScheduleTemplateRequiredOwnerIdRule:
    message: str

    def check(self, item: ScheduleTemplate) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleTemplateVersionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleTemplate) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ScheduleTemplateCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleTemplateValidator:
    """Runs every rule of a schedule template."""

    rules: list[ScheduleTemplateRule]

    def validate(self, item: ScheduleTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_template_validator() -> ScheduleTemplateValidator:
    return ScheduleTemplateValidator(
        rules=[ScheduleTemplateRequiredOwnerIdRule(message="schedule template needs a value"), ScheduleTemplateVersionRangeRule(min=64, max=1000), ScheduleTemplateCodeLengthRule(max_length=255)],
    )


class ScheduleTemplateStore(Protocol):
    """Keeps schedule templates by code."""

    def find(self, code: str) -> ScheduleTemplate | None: ...

    def save(self, item: ScheduleTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleTemplate]: ...


@dataclass
class MemoryScheduleTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleTemplate]
    order: list[str]

    def find(self, code: str) -> ScheduleTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleTemplate) -> None:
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

    def list(self) -> list[ScheduleTemplate]:
        out: list[ScheduleTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_template_store() -> ScheduleTemplateStore:
    return MemoryScheduleTemplateStore(items={}, order=[])


@dataclass
class CachedScheduleTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleTemplateStore
    entries: dict[str, ScheduleTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleTemplate]:
        return self.inner.list()


def new_cached_schedule_template_store(
    inner: MemoryScheduleTemplateStore,
    ttl: int,
    clock: Clock,
) -> ScheduleTemplateStore:
    return CachedScheduleTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleTemplateQuery:
    """Selects schedule templates. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleTemplate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleTemplate]) -> list[ScheduleTemplate]:
        matched: list[ScheduleTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_templates(store: ScheduleTemplateStore, query: ScheduleTemplateQuery) -> list[ScheduleTemplate]:
    return query.apply(store.list())


class ScheduleTemplateFactor(Protocol):
    """One step of the schedule template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleTemplate, value: float) -> float: ...


@dataclass
class FlaggedScheduleTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduleTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduleTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduleTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelScheduleTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ScheduleTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduleTemplateEngine:
    """Runs the schedule template steps in order and keeps a trace of each."""

    steps: list[ScheduleTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduleTemplate) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ScheduleTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schedule_template_engine(flags: Registry) -> ScheduleTemplateEngine:
    return ScheduleTemplateEngine(
        steps=[FlaggedScheduleTemplateAdjuster(flags=flags, flag="schedule-template-pending", percent=4.8), RoundingScheduleTemplateAdjuster(step=0.5), TieredScheduleTemplateAdjuster(bounds=[532.0, 3560.0, 5102.0, 9293.0], rates=[1.1, 0.81, 1.17, 0.92]), ChannelScheduleTemplateAdjuster(factors={"central": 0.89, "south": 1.21, "west": 0.8})],
        trace=[],
        floor=1.7,
        ceiling=37193.3,
    )


@dataclass
class ScheduleTemplateReport:
    """Totals of schedule templates by channel."""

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


def build_schedule_template_report(
    title: str,
    items: list[ScheduleTemplate],
    clock: Clock,
) -> ScheduleTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduleTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduleTemplateCoordinator:
    """Moves schedule templates through their life cycle and keeps a journal of what it did."""

    store: ScheduleTemplateStore
    validator: ScheduleTemplateValidator
    clock: Clock
    journal: list[str]
    engine: ScheduleTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule template {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleTemplateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleTemplateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule template {code} not found")
        result = self.engine.compute(item)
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


def new_schedule_template_coordinator(
    store: ScheduleTemplateStore,
    clock: Clock,
    flags: Registry,
) -> ScheduleTemplateCoordinator:
    return ScheduleTemplateCoordinator(
        store=store,
        validator=default_schedule_template_validator(),
        clock=clock,
        journal=[],
        engine=default_schedule_template_engine(flags),
    )


def probe_schedule_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def schedule_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55812.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55812.0:
            break
        spent += amount
        accepted += 1
    return accepted
