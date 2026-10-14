"""Access request schedules: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.threshold.masking_rule_policy import masking_rule_policy_bucket
from acme_data.domains.governance.masking_rule.threshold.masking_rule_threshold import MaskingRuleThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestScheduleStatus(StrEnum):
    """Where a access request schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AccessRequestSchedule:
    """One access request schedule, with what the planners need to act on it."""

    code: str
    title: str
    model_id: str
    summary: str
    starts_at: int
    status: AccessRequestScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AccessRequestScheduleStatus) -> bool:
        match self.status:
            case AccessRequestScheduleStatus.PROPOSED:
                match next_:
                    case AccessRequestScheduleStatus.APPROVED | AccessRequestScheduleStatus.REJECTED:
                        return True
                return False
            case AccessRequestScheduleStatus.APPROVED:
                return next_ == AccessRequestScheduleStatus.REJECTED or next_ == AccessRequestScheduleStatus.WITHDRAWN
            case AccessRequestScheduleStatus.REJECTED:
                match next_:
                    case AccessRequestScheduleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'access request schedule'} {self.code}"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> AccessRequestSchedule:
        return AccessRequestSchedule(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            summary=self.summary,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_access_request_schedule(code: str, title: str) -> AccessRequestSchedule:
    """Starts a access request schedule in status proposed."""
    return AccessRequestSchedule(
        code=code,
        title=title,
        model_id="",
        summary="",
        starts_at=0,
        status=AccessRequestScheduleStatus.PROPOSED,
    )


class AccessRequestScheduleRule(Protocol):
    """A rule a access request schedule must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestSchedule) -> list[str]: ...


@dataclass
class AccessRequestScheduleRequiredModelIdRule:
    message: str

    def check(self, item: AccessRequestSchedule) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestScheduleRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestScheduleRequiredTitleRule:
    message: str

    def check(self, item: AccessRequestSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestScheduleCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestScheduleValidator:
    """Runs every rule of a access request schedule."""

    rules: list[AccessRequestScheduleRule]

    def validate(self, item: AccessRequestSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_schedule_validator() -> AccessRequestScheduleValidator:
    return AccessRequestScheduleValidator(
        rules=[AccessRequestScheduleRequiredModelIdRule(message="access request schedule needs a value"), AccessRequestScheduleRequiredCodeRule(message="access request schedule needs an entry"), AccessRequestScheduleRequiredTitleRule(message="access request schedule needs a value"), AccessRequestScheduleCodePrefixRule(prefix="X")],
    )


class AccessRequestScheduleStore(Protocol):
    """Keeps access request schedules by code."""

    def find(self, code: str) -> AccessRequestSchedule | None: ...

    def save(self, item: AccessRequestSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestSchedule]: ...


@dataclass
class MemoryAccessRequestScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestSchedule]
    order: list[str]

    def find(self, code: str) -> AccessRequestSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestSchedule) -> None:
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

    def list(self) -> list[AccessRequestSchedule]:
        out: list[AccessRequestSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_schedule_store() -> AccessRequestScheduleStore:
    return MemoryAccessRequestScheduleStore(items={}, order=[])


@dataclass
class CachedAccessRequestScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestScheduleStore
    entries: dict[str, AccessRequestSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestSchedule]:
        return self.inner.list()


def new_cached_access_request_schedule_store(
    inner: MemoryAccessRequestScheduleStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestScheduleStore:
    return CachedAccessRequestScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestScheduleQuery:
    """Selects access request schedules. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestSchedule]) -> list[AccessRequestSchedule]:
        matched: list[AccessRequestSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_schedules(
    store: AccessRequestScheduleStore,
    query: AccessRequestScheduleQuery,
) -> list[AccessRequestSchedule]:
    return query.apply(store.list())


class AccessRequestScheduleFactor(Protocol):
    """One step of the access request schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestSchedule, value: float) -> float: ...


@dataclass
class MinimumAccessRequestScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAccessRequestScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAccessRequestScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AccessRequestScheduleStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: AccessRequestSchedule, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class AccessRequestScheduleEngine:
    """Runs the access request schedule steps in order and keeps a trace of each."""

    steps: list[AccessRequestScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AccessRequestSchedule) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_access_request_schedule_engine() -> AccessRequestScheduleEngine:
    return AccessRequestScheduleEngine(
        steps=[MinimumAccessRequestScheduleAdjuster(minimum=28.7), RoundingAccessRequestScheduleAdjuster(step=0.25), CapAccessRequestScheduleAdjuster(cap=46805.0), AccessRequestScheduleStartsAtOffsetAdjuster(weight=0.97)],
        trace=[],
        floor=4.7,
        ceiling=59143.3,
    )


@dataclass
class AccessRequestScheduleView:
    """How screens and exports show a access request schedule."""

    code: str
    title: str
    model_id_text: str
    summary: str
    starts_at: str
    status_label: str


def to_access_request_schedule_view(item: AccessRequestSchedule) -> AccessRequestScheduleView:
    return AccessRequestScheduleView(
        code=item.code,
        title=item.title,
        model_id_text=item.model_id,
        summary=item.summary,
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_schedule_views(items: list[AccessRequestSchedule]) -> list[AccessRequestScheduleView]:
    views: list[AccessRequestScheduleView] = []
    for item in items:
        views.append(to_access_request_schedule_view(item))
    return views


def sum_access_request_schedule_view(view: AccessRequestScheduleView) -> float:
    parsed_starts_at = int(view.starts_at)
    return float(parsed_starts_at)


@dataclass
class AccessRequestScheduleReport:
    """Totals of access request schedules by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_access_request_schedule_report(
    title: str,
    items: list[AccessRequestSchedule],
    clock: Clock,
) -> AccessRequestScheduleReport:
    groups: dict[str, list[AccessRequestSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AccessRequestSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AccessRequestScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_access_request_schedule_code(code: str) -> str:
    """Puts a access request schedule code in its canonical ARS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARS-"):
        return clean
    return f"ARS-{clean.replace(' ', '-')}"


def access_request_schedule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_access_request_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_masking_rule_thresholds_for_schedule(items: list[MaskingRuleThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_access_request_schedules_from_threshold(
    items: list[MaskingRuleThreshold],
) -> list[AccessRequestSchedule]:
    out: list[AccessRequestSchedule] = []
    for item in items:
        derived = new_access_request_schedule(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_access_request_schedule(item: AccessRequestSchedule) -> str:
    return masking_rule_policy_bucket(item.measured_value())
