"""Replay targets: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.metric.topic_metric import classify_topic_metric
from acme_data.domains.streaming.topic.metric.topic_variance import TopicVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ReplayTargetStatus(StrEnum):
    """Where a replay target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ReplayTarget:
    """The record of a replay target and its current status."""

    code: str
    name: str
    ceiling: float
    reviewer: str
    schema_version: int
    contact_email: str
    window_days: int
    status: ReplayTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ReplayTargetStatus) -> bool:
        match self.status:
            case ReplayTargetStatus.NEW:
                return next_ == ReplayTargetStatus.DONE
            case ReplayTargetStatus.QUEUED:
                match next_:
                    case ReplayTargetStatus.DONE | ReplayTargetStatus.FAILED:
                        return True
                return False
            case ReplayTargetStatus.RUNNING:
                return next_ == ReplayTargetStatus.DONE or next_ == ReplayTargetStatus.FAILED
            case ReplayTargetStatus.DONE:
                match next_:
                    case ReplayTargetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'replay target'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.window_days) + self.ceiling, 2)

    def copy(self) -> ReplayTarget:
        return ReplayTarget(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            reviewer=self.reviewer,
            schema_version=self.schema_version,
            contact_email=self.contact_email,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_replay_target(code: str, name: str) -> ReplayTarget:
    """Starts a replay target in status new."""
    return ReplayTarget(
        code=code,
        name=name,
        ceiling=0.0,
        reviewer="",
        schema_version=0,
        contact_email="",
        window_days=0,
        status=ReplayTargetStatus.NEW,
    )


class ReplayTargetRule(Protocol):
    """A rule a replay target must pass. Check returns its problems, or none."""

    def check(self, item: ReplayTarget) -> list[str]: ...


@dataclass
class ReplayTargetRequiredCodeRule:
    message: str

    def check(self, item: ReplayTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayTargetContactEmailLengthRule:
    max_length: int

    def check(self, item: ReplayTarget) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayTargetRequiredReviewerRule:
    message: str

    def check(self, item: ReplayTarget) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayTargetCodePrefixRule:
    prefix: str

    def check(self, item: ReplayTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ReplayTargetValidator:
    """Runs every rule of a replay target."""

    rules: list[ReplayTargetRule]

    def validate(self, item: ReplayTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_target_validator() -> ReplayTargetValidator:
    return ReplayTargetValidator(
        rules=[ReplayTargetRequiredCodeRule(message="replay target needs an entry"), ReplayTargetContactEmailLengthRule(max_length=3600), ReplayTargetRequiredReviewerRule(message="replay target needs a value"), ReplayTargetCodePrefixRule(prefix="ACM")],
    )


class ReplayTargetStore(Protocol):
    """Keeps replay targets by code."""

    def find(self, code: str) -> ReplayTarget | None: ...

    def save(self, item: ReplayTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayTarget]: ...


@dataclass
class MemoryReplayTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayTarget]
    order: list[str]

    def find(self, code: str) -> ReplayTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayTarget) -> None:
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

    def list(self) -> list[ReplayTarget]:
        out: list[ReplayTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_target_store() -> ReplayTargetStore:
    return MemoryReplayTargetStore(items={}, order=[])


@dataclass
class CachedReplayTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayTargetStore
    entries: dict[str, ReplayTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayTarget]:
        return self.inner.list()


def new_cached_replay_target_store(inner: MemoryReplayTargetStore, ttl: int, clock: Clock) -> ReplayTargetStore:
    return CachedReplayTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayTargetQuery:
    """Selects replay targets. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayTarget]) -> list[ReplayTarget]:
        matched: list[ReplayTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_targets(store: ReplayTargetStore, query: ReplayTargetQuery) -> list[ReplayTarget]:
    return query.apply(store.list())


class ReplayTargetAdjuster(Protocol):
    """One step of the replay target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayTarget, value: float) -> float: ...


@dataclass
class MinimumReplayTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedReplayTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredReplayTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameReplayTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ReplayTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapReplayTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingReplayTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ReplayTargetEngine:
    """Runs the replay target steps in order and keeps a trace of each."""

    steps: list[ReplayTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplayTarget) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_target_engine(flags: Registry) -> ReplayTargetEngine:
    return ReplayTargetEngine(
        steps=[MinimumReplayTargetAdjuster(minimum=30.2), FlaggedReplayTargetAdjuster(flags=flags, flag="replay-target-regional", percent=-0.7), TieredReplayTargetAdjuster(bounds=[2542.0, 5276.0, 7630.0, 7965.0], rates=[0.9, 1.06, 1.0, 1.19]), NameReplayTargetAdjuster(factors={"retail": 1.26}), CapReplayTargetAdjuster(cap=42407.0), RoundingReplayTargetAdjuster(step=5.0)],
        trace=[],
        floor=0.6,
        ceiling=11222.7,
    )


@dataclass
class ReplayTargetView:
    """How screens and exports show a replay target."""

    code: str
    name_text: str
    ceiling: str
    reviewer: str
    schema_version: str
    contact_email_text: str
    window_days_text: str
    status_label: str


def to_replay_target_view(item: ReplayTarget) -> ReplayTargetView:
    return ReplayTargetView(
        code=item.code,
        name_text=item.name,
        ceiling=format(item.ceiling, ".2f"),
        reviewer=truncate(item.reviewer, 64),
        schema_version=str(item.schema_version),
        contact_email_text=truncate(item.contact_email, 120),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_replay_target_views(items: list[ReplayTarget]) -> list[ReplayTargetView]:
    views: list[ReplayTargetView] = []
    for item in items:
        views.append(to_replay_target_view(item))
    return views


def sum_replay_target_view(view: ReplayTargetView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_schema_version = int(view.schema_version)
    parsed_window_days = int(view.window_days_text)
    return parsed_ceiling + float(parsed_schema_version) + float(parsed_window_days)


@dataclass
class ReplayTargetReport:
    """Totals of replay targets by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_replay_target_report(title: str, items: list[ReplayTarget], clock: Clock) -> ReplayTargetReport:
    groups: dict[str, list[ReplayTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ReplayTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ReplayTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ReplayTargetManager:
    """Moves replay targets through their life cycle and keeps a journal of what it did."""

    store: ReplayTargetStore
    validator: ReplayTargetValidator
    clock: Clock
    journal: list[str]
    engine: ReplayTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay target {code} not found")
        result = self.engine.price(item)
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


def new_replay_target_manager(store: ReplayTargetStore, clock: Clock, flags: Registry) -> ReplayTargetManager:
    return ReplayTargetManager(
        store=store,
        validator=default_replay_target_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_target_engine(flags),
    )


def normalize_replay_target_code(code: str) -> str:
    """Puts a replay target code in its canonical RT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RT-"):
        return clean
    return f"RT-{clean.replace(' ', '-')}"


def probe_replay_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_topic_variances_for_target(items: list[TopicVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_replay_targets_from_variance(items: list[TopicVariance]) -> list[ReplayTarget]:
    out: list[ReplayTarget] = []
    for item in items:
        derived = new_replay_target(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def derive_replay_target(item: ReplayTarget) -> str:
    return classify_topic_metric(item.projected_volume())
