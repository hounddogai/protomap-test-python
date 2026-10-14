"""Join path groups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class JoinPathGroupStatus(StrEnum):
    """Where a join path group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class JoinPathGroup:
    """The record of a join path group and its current status."""

    code: str
    title: str
    name: str
    watermark: int
    owner_id: str
    checksum: str
    owner_team: str
    status: JoinPathGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: JoinPathGroupStatus) -> bool:
        match self.status:
            case JoinPathGroupStatus.OPEN:
                return next_ == JoinPathGroupStatus.RESOLVED or next_ == JoinPathGroupStatus.REOPENED
            case JoinPathGroupStatus.IN_REVIEW:
                match next_:
                    case JoinPathGroupStatus.REOPENED | JoinPathGroupStatus.ARCHIVED:
                        return True
                return False
            case JoinPathGroupStatus.RESOLVED:
                return next_ == JoinPathGroupStatus.ARCHIVED
            case JoinPathGroupStatus.REOPENED:
                return next_ == JoinPathGroupStatus.ARCHIVED
        return False

    def move_to(self, next_: JoinPathGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> JoinPathGroup:
        return JoinPathGroup(
            code=self.code,
            title=self.title,
            name=self.name,
            watermark=self.watermark,
            owner_id=self.owner_id,
            checksum=self.checksum,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_join_path_group(code: str, title: str) -> JoinPathGroup:
    """Starts a join path group in status open."""
    return JoinPathGroup(
        code=code,
        title=title,
        name="",
        watermark=0,
        owner_id="",
        checksum="",
        owner_team="",
        status=JoinPathGroupStatus.OPEN,
    )


class JoinPathGroupRule(Protocol):
    """A rule a join path group must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathGroup) -> list[str]: ...


@dataclass
class JoinPathGroupTitleLengthRule:
    max_length: int

    def check(self, item: JoinPathGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathGroupNameLengthRule:
    max_length: int

    def check(self, item: JoinPathGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathGroupWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathGroup) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class JoinPathGroupAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: JoinPathGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is duplicated"]
        return []


@dataclass
class JoinPathGroupRequiredNameRule:
    message: str

    def check(self, item: JoinPathGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathGroupValidator:
    """Runs every rule of a join path group."""

    rules: list[JoinPathGroupRule]

    def validate(self, item: JoinPathGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_group_validator() -> JoinPathGroupValidator:
    return JoinPathGroupValidator(
        rules=[JoinPathGroupTitleLengthRule(max_length=255), JoinPathGroupNameLengthRule(max_length=255), JoinPathGroupWatermarkRangeRule(min=64, max=1000), JoinPathGroupAllowedOwnerTeamRule(allowed=["primary", "legacy"]), JoinPathGroupRequiredNameRule(message="join path group needs an entry")],
    )


class JoinPathGroupStore(Protocol):
    """Keeps join path groups by code."""

    def find(self, code: str) -> JoinPathGroup | None: ...

    def save(self, item: JoinPathGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathGroup]: ...


@dataclass
class MemoryJoinPathGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathGroup]
    order: list[str]

    def find(self, code: str) -> JoinPathGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathGroup) -> None:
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

    def list(self) -> list[JoinPathGroup]:
        out: list[JoinPathGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_group_store() -> JoinPathGroupStore:
    return MemoryJoinPathGroupStore(items={}, order=[])


@dataclass
class CachedJoinPathGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathGroupStore
    entries: dict[str, JoinPathGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathGroup]:
        return self.inner.list()


def new_cached_join_path_group_store(inner: MemoryJoinPathGroupStore, ttl: int, clock: Clock) -> JoinPathGroupStore:
    return CachedJoinPathGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathGroupQuery:
    """Selects join path groups. Empty fields match all."""

    owner_team: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathGroup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathGroup]) -> list[JoinPathGroup]:
        matched: list[JoinPathGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_groups(store: JoinPathGroupStore, query: JoinPathGroupQuery) -> list[JoinPathGroup]:
    return query.apply(store.list())


class JoinPathGroupModifier(Protocol):
    """One step of the join path group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathGroup, value: float) -> float: ...


@dataclass
class FlaggedJoinPathGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapJoinPathGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredJoinPathGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: JoinPathGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamJoinPathGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: JoinPathGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumJoinPathGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class JoinPathGroupWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: JoinPathGroup, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class JoinPathGroupEngine:
    """Runs the join path group steps in order and keeps a trace of each."""

    steps: list[JoinPathGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: JoinPathGroup) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[JoinPathGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_join_path_group_engine(flags: Registry) -> JoinPathGroupEngine:
    return JoinPathGroupEngine(
        steps=[FlaggedJoinPathGroupAdjuster(flags=flags, flag="join-path-group-rolling", percent=-8.9), CapJoinPathGroupAdjuster(cap=47635.0), TieredJoinPathGroupAdjuster(bounds=[1877.0, 5420.0, 7320.0, 8229.0], rates=[0.86, 0.83, 0.93, 1.11]), OwnerTeamJoinPathGroupAdjuster(factors={"north": 0.76}), MinimumJoinPathGroupAdjuster(minimum=40.3), JoinPathGroupWatermarkOffsetAdjuster(weight=0.66)],
        trace=[],
        floor=4.1,
        ceiling=1202.6,
    )


@dataclass
class JoinPathGroupDesk:
    """Moves join path groups through their life cycle and keeps a journal of what it did."""

    store: JoinPathGroupStore
    validator: JoinPathGroupValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path group {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathGroupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathGroupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path group {code} not found")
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


def new_join_path_group_desk(store: JoinPathGroupStore, clock: Clock, flags: Registry) -> JoinPathGroupDesk:
    return JoinPathGroupDesk(
        store=store,
        validator=default_join_path_group_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_group_engine(flags),
    )


def probe_join_path_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_join_path_group(score: float) -> str:
    """Names the band a join path group score falls in."""
    if score < 26.3:
        return "elevated"
    if score < 62.3:
        return "minimal"
    if score < 92.6:
        return "ok"
    return "medium"


def join_path_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64263.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64263.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_join_path_group_code(code: str) -> str:
    """Puts a join path group code in its canonical JPG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPG-"):
        return clean
    return f"JPG-{clean.replace(' ', '-')}"
