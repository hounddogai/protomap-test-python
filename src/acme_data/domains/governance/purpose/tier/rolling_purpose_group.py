"""Rolling purpose groups: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingPurposeGroupStatus(StrEnum):
    """Where a rolling purpose group is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingPurposeGroup:
    """One rolling purpose group, with what the planners need to act on it."""

    code: str
    title: str
    accuracy: float
    bytes_scanned: int
    owner_team: str
    ends_at: int
    status: RollingPurposeGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingPurposeGroupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingPurposeGroupStatus) -> bool:
        match self.status:
            case RollingPurposeGroupStatus.CREATED:
                match next_:
                    case RollingPurposeGroupStatus.RETIRED:
                        return True
                return False
            case RollingPurposeGroupStatus.VALIDATED:
                match next_:
                    case RollingPurposeGroupStatus.PUBLISHED:
                        return True
                return False
            case RollingPurposeGroupStatus.PUBLISHED:
                match next_:
                    case RollingPurposeGroupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingPurposeGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling purpose group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(float(self.ends_at) - self.accuracy, 2)

    def copy(self) -> RollingPurposeGroup:
        return RollingPurposeGroup(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            bytes_scanned=self.bytes_scanned,
            owner_team=self.owner_team,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_purpose_group(code: str, title: str) -> RollingPurposeGroup:
    """Starts a rolling purpose group in status created."""
    return RollingPurposeGroup(
        code=code,
        title=title,
        accuracy=0.0,
        bytes_scanned=0,
        owner_team="",
        ends_at=0,
        status=RollingPurposeGroupStatus.CREATED,
    )


class RollingPurposeGroupRule(Protocol):
    """A rule a rolling purpose group must pass. Check returns its problems, or none."""

    def check(self, item: RollingPurposeGroup) -> list[str]: ...


@dataclass
class RollingPurposeGroupOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RollingPurposeGroup) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingPurposeGroupCodePrefixRule:
    prefix: str

    def check(self, item: RollingPurposeGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingPurposeGroupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RollingPurposeGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class RollingPurposeGroupRequiredTitleRule:
    message: str

    def check(self, item: RollingPurposeGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingPurposeGroupRequiredOwnerTeamRule:
    message: str

    def check(self, item: RollingPurposeGroup) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingPurposeGroupValidator:
    """Runs every rule of a rolling purpose group."""

    rules: list[RollingPurposeGroupRule]

    def validate(self, item: RollingPurposeGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingPurposeGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingPurposeGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_purpose_group_validator() -> RollingPurposeGroupValidator:
    return RollingPurposeGroupValidator(
        rules=[RollingPurposeGroupOwnerTeamLengthRule(max_length=80), RollingPurposeGroupCodePrefixRule(prefix="X"), RollingPurposeGroupAllowedTitleRule(allowed=["seasonal", "legacy"]), RollingPurposeGroupRequiredTitleRule(message="rolling purpose group needs a value"), RollingPurposeGroupRequiredOwnerTeamRule(message="rolling purpose group needs this field")],
    )


class RollingPurposeGroupStore(Protocol):
    """Keeps rolling purpose groups by code."""

    def find(self, code: str) -> RollingPurposeGroup | None: ...

    def save(self, item: RollingPurposeGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingPurposeGroup]: ...


@dataclass
class MemoryRollingPurposeGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingPurposeGroup]
    order: list[str]

    def find(self, code: str) -> RollingPurposeGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingPurposeGroup) -> None:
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

    def list(self) -> list[RollingPurposeGroup]:
        out: list[RollingPurposeGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_purpose_group_store() -> RollingPurposeGroupStore:
    return MemoryRollingPurposeGroupStore(items={}, order=[])


@dataclass
class CachedRollingPurposeGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingPurposeGroupStore
    entries: dict[str, RollingPurposeGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingPurposeGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingPurposeGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingPurposeGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingPurposeGroup]:
        return self.inner.list()


def new_cached_rolling_purpose_group_store(
    inner: MemoryRollingPurposeGroupStore,
    ttl: int,
    clock: Clock,
) -> RollingPurposeGroupStore:
    return CachedRollingPurposeGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingPurposeGroupQuery:
    """Selects rolling purpose groups. Empty fields match all."""

    owner_team: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingPurposeGroup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingPurposeGroup]) -> list[RollingPurposeGroup]:
        matched: list[RollingPurposeGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_purpose_groups(
    store: RollingPurposeGroupStore,
    query: RollingPurposeGroupQuery,
) -> list[RollingPurposeGroup]:
    return query.apply(store.list())


class RollingPurposeGroupAdjuster(Protocol):
    """One step of the rolling purpose group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingPurposeGroup, value: float) -> float: ...


@dataclass
class RollingPurposeGroupEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: RollingPurposeGroup, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class OwnerTeamRollingPurposeGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RollingPurposeGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRollingPurposeGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingPurposeGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingPurposeGroupEngine:
    """Runs the rolling purpose group steps in order and keeps a trace of each."""

    steps: list[RollingPurposeGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingPurposeGroup) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingPurposeGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_purpose_group_engine(flags: Registry) -> RollingPurposeGroupEngine:
    return RollingPurposeGroupEngine(
        steps=[RollingPurposeGroupEndsAtOffsetAdjuster(weight=1.6), OwnerTeamRollingPurposeGroupAdjuster(factors={"west": 0.9}), FlaggedRollingPurposeGroupAdjuster(flags=flags, flag="rolling-purpose-group-regional", percent=5.7)],
        trace=[],
        floor=1.9,
        ceiling=70347.7,
    )


@dataclass
class RollingPurposeGroupView:
    """How screens and exports show a rolling purpose group."""

    code_text: str
    title: str
    accuracy: str
    bytes_scanned: str
    owner_team_text: str
    ends_at_text: str
    status_label: str


def to_rolling_purpose_group_view(item: RollingPurposeGroup) -> RollingPurposeGroupView:
    return RollingPurposeGroupView(
        code_text=truncate(item.code, 80),
        title=item.title,
        accuracy=format(item.accuracy, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        owner_team_text=truncate(item.owner_team, 64),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_purpose_group_views(items: list[RollingPurposeGroup]) -> list[RollingPurposeGroupView]:
    views: list[RollingPurposeGroupView] = []
    for item in items:
        views.append(to_rolling_purpose_group_view(item))
    return views


def sum_rolling_purpose_group_view(view: RollingPurposeGroupView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_accuracy + float(parsed_bytes_scanned) + float(parsed_ends_at)


@dataclass
class RollingPurposeGroupReport:
    """Totals of rolling purpose groups by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_rolling_purpose_group_report(
    title: str,
    items: list[RollingPurposeGroup],
    clock: Clock,
) -> RollingPurposeGroupReport:
    groups: dict[str, list[RollingPurposeGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingPurposeGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return RollingPurposeGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingPurposeGroupCoordinator:
    """Moves rolling purpose groups through their life cycle and keeps a journal of what it did."""

    store: RollingPurposeGroupStore
    validator: RollingPurposeGroupValidator
    clock: Clock
    journal: list[str]
    engine: RollingPurposeGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling purpose group {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingPurposeGroupStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling purpose group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingPurposeGroupStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling purpose group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_purpose_group_coordinator(
    store: RollingPurposeGroupStore,
    clock: Clock,
    flags: Registry,
) -> RollingPurposeGroupCoordinator:
    return RollingPurposeGroupCoordinator(
        store=store,
        validator=default_rolling_purpose_group_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_purpose_group_engine(flags),
    )


def rolling_purpose_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rolling_purpose_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-purpose-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_purpose_group_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_rolling_purpose_group(score: float) -> str:
    """Names the band a rolling purpose group score falls in."""
    if score < 17.1:
        return "ok"
    if score < 29.7:
        return "medium"
    if score < 63.6:
        return "minimal"
    if score < 72.0:
        return "low"
    return "watch"
