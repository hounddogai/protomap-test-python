"""Global schedule drafts: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalScheduleDraftStatus(StrEnum):
    """Where a global schedule draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalScheduleDraft:
    """One global schedule draft, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    quantity: int
    version: int
    external_ref: str
    channel: str
    status: GlobalScheduleDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalScheduleDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalScheduleDraftStatus) -> bool:
        match self.status:
            case GlobalScheduleDraftStatus.PLANNED:
                match next_:
                    case GlobalScheduleDraftStatus.IN_PROGRESS | GlobalScheduleDraftStatus.COMPLETED:
                        return True
                return False
            case GlobalScheduleDraftStatus.SCHEDULED:
                return next_ == GlobalScheduleDraftStatus.COMPLETED or next_ == GlobalScheduleDraftStatus.CANCELLED
            case GlobalScheduleDraftStatus.IN_PROGRESS:
                return next_ == GlobalScheduleDraftStatus.COMPLETED
            case GlobalScheduleDraftStatus.COMPLETED:
                return next_ == GlobalScheduleDraftStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalScheduleDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global schedule draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'global schedule draft'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.version) * self.drift, 2)

    def copy(self) -> GlobalScheduleDraft:
        return GlobalScheduleDraft(
            code=self.code,
            name=self.name,
            drift=self.drift,
            quantity=self.quantity,
            version=self.version,
            external_ref=self.external_ref,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_schedule_draft(code: str, name: str) -> GlobalScheduleDraft:
    """Starts a global schedule draft in status planned."""
    return GlobalScheduleDraft(
        code=code,
        name=name,
        drift=0.0,
        quantity=0,
        version=0,
        external_ref="",
        channel="",
        status=GlobalScheduleDraftStatus.PLANNED,
    )


class GlobalScheduleDraftRule(Protocol):
    """A rule a global schedule draft must pass. Check returns its problems, or none."""

    def check(self, item: GlobalScheduleDraft) -> list[str]: ...


@dataclass
class GlobalScheduleDraftExternalRefLengthRule:
    max_length: int

    def check(self, item: GlobalScheduleDraft) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalScheduleDraftRequiredNameRule:
    message: str

    def check(self, item: GlobalScheduleDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalScheduleDraftCodeLengthRule:
    max_length: int

    def check(self, item: GlobalScheduleDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalScheduleDraftRequiredCodeRule:
    message: str

    def check(self, item: GlobalScheduleDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalScheduleDraftDriftRangeRule:
    min: float
    max: float

    def check(self, item: GlobalScheduleDraft) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class GlobalScheduleDraftValidator:
    """Runs every rule of a global schedule draft."""

    rules: list[GlobalScheduleDraftRule]

    def validate(self, item: GlobalScheduleDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalScheduleDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalScheduleDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_schedule_draft_validator() -> GlobalScheduleDraftValidator:
    return GlobalScheduleDraftValidator(
        rules=[GlobalScheduleDraftExternalRefLengthRule(max_length=1000), GlobalScheduleDraftRequiredNameRule(message="global schedule draft needs an entry"), GlobalScheduleDraftCodeLengthRule(max_length=16), GlobalScheduleDraftRequiredCodeRule(message="global schedule draft needs an entry"), GlobalScheduleDraftDriftRangeRule(min=0.0, max=838.4)],
    )


class GlobalScheduleDraftStore(Protocol):
    """Keeps global schedule drafts by code."""

    def find(self, code: str) -> GlobalScheduleDraft | None: ...

    def save(self, item: GlobalScheduleDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalScheduleDraft]: ...


@dataclass
class MemoryGlobalScheduleDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalScheduleDraft]
    order: list[str]

    def find(self, code: str) -> GlobalScheduleDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalScheduleDraft) -> None:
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

    def list(self) -> list[GlobalScheduleDraft]:
        out: list[GlobalScheduleDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_schedule_draft_store() -> GlobalScheduleDraftStore:
    return MemoryGlobalScheduleDraftStore(items={}, order=[])


@dataclass
class CachedGlobalScheduleDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalScheduleDraftStore
    entries: dict[str, GlobalScheduleDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalScheduleDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalScheduleDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalScheduleDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalScheduleDraft]:
        return self.inner.list()


def new_cached_global_schedule_draft_store(
    inner: MemoryGlobalScheduleDraftStore,
    ttl: int,
    clock: Clock,
) -> GlobalScheduleDraftStore:
    return CachedGlobalScheduleDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalScheduleDraftQuery:
    """Selects global schedule drafts. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalScheduleDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalScheduleDraft]) -> list[GlobalScheduleDraft]:
        matched: list[GlobalScheduleDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_schedule_drafts(
    store: GlobalScheduleDraftStore,
    query: GlobalScheduleDraftQuery,
) -> list[GlobalScheduleDraft]:
    return query.apply(store.list())


class GlobalScheduleDraftFactor(Protocol):
    """One step of the global schedule draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalScheduleDraft, value: float) -> float: ...


@dataclass
class PercentGlobalScheduleDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalScheduleDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelGlobalScheduleDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: GlobalScheduleDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlobalScheduleDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalScheduleDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalScheduleDraftEngine:
    """Runs the global schedule draft steps in order and keeps a trace of each."""

    steps: list[GlobalScheduleDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalScheduleDraft) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[GlobalScheduleDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_schedule_draft_engine(flags: Registry) -> GlobalScheduleDraftEngine:
    return GlobalScheduleDraftEngine(
        steps=[PercentGlobalScheduleDraftAdjuster(percent=23.8), ChannelGlobalScheduleDraftAdjuster(factors={"retail": 1.11, "west": 0.98}), FlaggedGlobalScheduleDraftAdjuster(flags=flags, flag="global-schedule-draft-weighted", percent=5.5)],
        trace=[],
        floor=0.4,
        ceiling=28743.6,
    )


@dataclass
class GlobalScheduleDraftView:
    """How screens and exports show a global schedule draft."""

    code_text: str
    name: str
    drift: str
    quantity_text: str
    version_text: str
    external_ref: str
    channel_text: str
    status_label: str


def to_global_schedule_draft_view(item: GlobalScheduleDraft) -> GlobalScheduleDraftView:
    return GlobalScheduleDraftView(
        code_text=item.code,
        name=item.name,
        drift=format(item.drift, ".2f"),
        quantity_text=str(item.quantity),
        version_text=str(item.version),
        external_ref=item.external_ref,
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_global_schedule_draft_views(items: list[GlobalScheduleDraft]) -> list[GlobalScheduleDraftView]:
    views: list[GlobalScheduleDraftView] = []
    for item in items:
        views.append(to_global_schedule_draft_view(item))
    return views


def sum_global_schedule_draft_view(view: GlobalScheduleDraftView) -> float:
    parsed_drift = float(view.drift)
    parsed_quantity = int(view.quantity_text)
    parsed_version = int(view.version_text)
    return parsed_drift + float(parsed_quantity) + float(parsed_version)


@dataclass
class GlobalScheduleDraftReport:
    """Totals of global schedule drafts by channel."""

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


def build_global_schedule_draft_report(
    title: str,
    items: list[GlobalScheduleDraft],
    clock: Clock,
) -> GlobalScheduleDraftReport:
    groups: dict[str, list[GlobalScheduleDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalScheduleDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return GlobalScheduleDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalScheduleDraftCoordinator:
    """Moves global schedule drafts through their life cycle and keeps a journal of what it did."""

    store: GlobalScheduleDraftStore
    validator: GlobalScheduleDraftValidator
    clock: Clock
    journal: list[str]
    engine: GlobalScheduleDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schedule draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalScheduleDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schedule draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalScheduleDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schedule draft {code} not found")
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


def new_global_schedule_draft_coordinator(
    store: GlobalScheduleDraftStore,
    clock: Clock,
    flags: Registry,
) -> GlobalScheduleDraftCoordinator:
    return GlobalScheduleDraftCoordinator(
        store=store,
        validator=default_global_schedule_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_global_schedule_draft_engine(flags),
    )


def global_schedule_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_schedule_draft(score: float) -> str:
    """Names the band a global schedule draft score falls in."""
    if score < 12.2:
        return "minimal"
    if score < 35.4:
        return "low"
    return "high"


def merge_global_schedule_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_schedule_draft_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
