"""Join path profiles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class JoinPathProfileStatus(StrEnum):
    """Where a join path profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class JoinPathProfile:
    """A join path profile. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    model_id: str
    phone: str
    status: JoinPathProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: JoinPathProfileStatus) -> bool:
        match self.status:
            case JoinPathProfileStatus.PROPOSED:
                match next_:
                    case JoinPathProfileStatus.REJECTED:
                        return True
                return False
            case JoinPathProfileStatus.APPROVED:
                return next_ == JoinPathProfileStatus.REJECTED or next_ == JoinPathProfileStatus.WITHDRAWN
            case JoinPathProfileStatus.REJECTED:
                return next_ == JoinPathProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: JoinPathProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> JoinPathProfile:
        return JoinPathProfile(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            model_id=self.model_id,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_join_path_profile(code: str, name: str) -> JoinPathProfile:
    """Starts a join path profile in status proposed."""
    return JoinPathProfile(
        code=code,
        name=name,
        window_days=0,
        model_id="",
        phone="",
        status=JoinPathProfileStatus.PROPOSED,
    )


class JoinPathProfileRule(Protocol):
    """A rule a join path profile must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathProfile) -> list[str]: ...


@dataclass
class JoinPathProfileNameLengthRule:
    max_length: int

    def check(self, item: JoinPathProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathProfileCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathProfileModelIdLengthRule:
    max_length: int

    def check(self, item: JoinPathProfile) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathProfilePhoneLengthRule:
    max_length: int

    def check(self, item: JoinPathProfile) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathProfileValidator:
    """Runs every rule of a join path profile."""

    rules: list[JoinPathProfileRule]

    def validate(self, item: JoinPathProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_profile_validator() -> JoinPathProfileValidator:
    return JoinPathProfileValidator(
        rules=[JoinPathProfileNameLengthRule(max_length=80), JoinPathProfileCodeLengthRule(max_length=86400), JoinPathProfileModelIdLengthRule(max_length=3600), JoinPathProfilePhoneLengthRule(max_length=64)],
    )


class JoinPathProfileStore(Protocol):
    """Keeps join path profiles by code."""

    def find(self, code: str) -> JoinPathProfile | None: ...

    def save(self, item: JoinPathProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathProfile]: ...


@dataclass
class MemoryJoinPathProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathProfile]
    order: list[str]

    def find(self, code: str) -> JoinPathProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathProfile) -> None:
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

    def list(self) -> list[JoinPathProfile]:
        out: list[JoinPathProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_profile_store() -> JoinPathProfileStore:
    return MemoryJoinPathProfileStore(items={}, order=[])


@dataclass
class CachedJoinPathProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathProfileStore
    entries: dict[str, JoinPathProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathProfile]:
        return self.inner.list()


def new_cached_join_path_profile_store(
    inner: MemoryJoinPathProfileStore,
    ttl: int,
    clock: Clock,
) -> JoinPathProfileStore:
    return CachedJoinPathProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathProfileQuery:
    """Selects join path profiles. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathProfile]) -> list[JoinPathProfile]:
        matched: list[JoinPathProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_profiles(store: JoinPathProfileStore, query: JoinPathProfileQuery) -> list[JoinPathProfile]:
    return query.apply(store.list())


class JoinPathProfileAdjuster(Protocol):
    """One step of the join path profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathProfile, value: float) -> float: ...


@dataclass
class RoundingJoinPathProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumJoinPathProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentJoinPathProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathProfileWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: JoinPathProfile, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class FlaggedJoinPathProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapJoinPathProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class JoinPathProfileEngine:
    """Runs the join path profile steps in order and keeps a trace of each."""

    steps: list[JoinPathProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: JoinPathProfile) -> float:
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

    def evaluate_all(self, items: list[JoinPathProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_join_path_profile_engine(flags: Registry) -> JoinPathProfileEngine:
    return JoinPathProfileEngine(
        steps=[RoundingJoinPathProfileAdjuster(step=1.0), MinimumJoinPathProfileAdjuster(minimum=33.2), PercentJoinPathProfileAdjuster(percent=18.2), JoinPathProfileWindowDaysOffsetAdjuster(weight=1.46), FlaggedJoinPathProfileAdjuster(flags=flags, flag="join-path-profile-rolling", percent=-2.7), CapJoinPathProfileAdjuster(cap=14545.0)],
        trace=[],
        floor=4.6,
        ceiling=8187.3,
    )


@dataclass
class JoinPathProfileView:
    """How screens and exports show a join path profile."""

    code: str
    name: str
    window_days: str
    model_id: str
    phone: str
    status_label: str


def to_join_path_profile_view(item: JoinPathProfile) -> JoinPathProfileView:
    return JoinPathProfileView(
        code=item.code,
        name=item.name,
        window_days=str(item.window_days),
        model_id=item.model_id,
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_join_path_profile_views(items: list[JoinPathProfile]) -> list[JoinPathProfileView]:
    views: list[JoinPathProfileView] = []
    for item in items:
        views.append(to_join_path_profile_view(item))
    return views


def sum_join_path_profile_view(view: JoinPathProfileView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class JoinPathProfileService:
    """Moves join path profiles through their life cycle and keeps a journal of what it did."""

    store: JoinPathProfileStore
    validator: JoinPathProfileValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path profile {code} not found")
        result = self.engine.compute(item)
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


def new_join_path_profile_service(
    store: JoinPathProfileStore,
    clock: Clock,
    flags: Registry,
) -> JoinPathProfileService:
    return JoinPathProfileService(
        store=store,
        validator=default_join_path_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_profile_engine(flags),
    )


def join_path_profile_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_join_path_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
