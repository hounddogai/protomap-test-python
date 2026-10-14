"""Manual tag policy profiles: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ManualTagPolicyProfileStatus(StrEnum):
    """Where a manual tag policy profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualTagPolicyProfile:
    """A manual tag policy profile. Its code is unique within a tenant."""

    code: str
    name: str
    ends_at: int
    locale: str
    currency: str
    updated_at: int
    rate: float
    archived: bool
    batch_size: int
    status: ManualTagPolicyProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTagPolicyProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualTagPolicyProfileStatus) -> bool:
        match self.status:
            case ManualTagPolicyProfileStatus.PROPOSED:
                match next_:
                    case ManualTagPolicyProfileStatus.APPROVED | ManualTagPolicyProfileStatus.REJECTED:
                        return True
                return False
            case ManualTagPolicyProfileStatus.APPROVED:
                return next_ == ManualTagPolicyProfileStatus.WITHDRAWN
            case ManualTagPolicyProfileStatus.REJECTED:
                match next_:
                    case ManualTagPolicyProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualTagPolicyProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual tag policy profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(float(self.ends_at) * self.rate, 2)

    def copy(self) -> ManualTagPolicyProfile:
        return ManualTagPolicyProfile(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            locale=self.locale,
            currency=self.currency,
            updated_at=self.updated_at,
            rate=self.rate,
            archived=self.archived,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_tag_policy_profile(code: str, name: str) -> ManualTagPolicyProfile:
    """Starts a manual tag policy profile in status proposed."""
    return ManualTagPolicyProfile(
        code=code,
        name=name,
        ends_at=0,
        locale="",
        currency="",
        updated_at=0,
        rate=0.0,
        archived=False,
        batch_size=0,
        status=ManualTagPolicyProfileStatus.PROPOSED,
    )


class ManualTagPolicyProfileRule(Protocol):
    """A rule a manual tag policy profile must pass. Check returns its problems, or none."""

    def check(self, item: ManualTagPolicyProfile) -> list[str]: ...


@dataclass
class ManualTagPolicyProfileUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualTagPolicyProfile) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class ManualTagPolicyProfileCodeLengthRule:
    max_length: int

    def check(self, item: ManualTagPolicyProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualTagPolicyProfileArchivedGuardRule:
    limit: int

    def check(self, item: ManualTagPolicyProfile) -> list[str]:
        if item.archived and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class ManualTagPolicyProfileCodePrefixRule:
    prefix: str

    def check(self, item: ManualTagPolicyProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualTagPolicyProfileValidator:
    """Runs every rule of a manual tag policy profile."""

    rules: list[ManualTagPolicyProfileRule]

    def validate(self, item: ManualTagPolicyProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualTagPolicyProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTagPolicyProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_tag_policy_profile_validator() -> ManualTagPolicyProfileValidator:
    return ManualTagPolicyProfileValidator(
        rules=[ManualTagPolicyProfileUpdatedAtRangeRule(min=64, max=80), ManualTagPolicyProfileCodeLengthRule(max_length=255), ManualTagPolicyProfileArchivedGuardRule(limit=64), ManualTagPolicyProfileCodePrefixRule(prefix="ACM")],
    )


class ManualTagPolicyProfileStore(Protocol):
    """Keeps manual tag policy profiles by code."""

    def find(self, code: str) -> ManualTagPolicyProfile | None: ...

    def save(self, item: ManualTagPolicyProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualTagPolicyProfile]: ...


@dataclass
class MemoryManualTagPolicyProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualTagPolicyProfile]
    order: list[str]

    def find(self, code: str) -> ManualTagPolicyProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualTagPolicyProfile) -> None:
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

    def list(self) -> list[ManualTagPolicyProfile]:
        out: list[ManualTagPolicyProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_tag_policy_profile_store() -> ManualTagPolicyProfileStore:
    return MemoryManualTagPolicyProfileStore(items={}, order=[])


@dataclass
class CachedManualTagPolicyProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualTagPolicyProfileStore
    entries: dict[str, ManualTagPolicyProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualTagPolicyProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualTagPolicyProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualTagPolicyProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualTagPolicyProfile]:
        return self.inner.list()


def new_cached_manual_tag_policy_profile_store(
    inner: MemoryManualTagPolicyProfileStore,
    ttl: int,
    clock: Clock,
) -> ManualTagPolicyProfileStore:
    return CachedManualTagPolicyProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualTagPolicyProfileQuery:
    """Selects manual tag policy profiles. Empty fields match all."""

    locale: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualTagPolicyProfile) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualTagPolicyProfile]) -> list[ManualTagPolicyProfile]:
        matched: list[ManualTagPolicyProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_tag_policy_profiles(
    store: ManualTagPolicyProfileStore,
    query: ManualTagPolicyProfileQuery,
) -> list[ManualTagPolicyProfile]:
    return query.apply(store.list())


class ManualTagPolicyProfileStep(Protocol):
    """One step of the manual tag policy profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualTagPolicyProfile, value: float) -> float: ...


@dataclass
class ManualTagPolicyProfileBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: ManualTagPolicyProfile, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class RoundingManualTagPolicyProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualTagPolicyProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualTagPolicyProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualTagPolicyProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualTagPolicyProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualTagPolicyProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumManualTagPolicyProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualTagPolicyProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualTagPolicyProfileEngine:
    """Runs the manual tag policy profile steps in order and keeps a trace of each."""

    steps: list[ManualTagPolicyProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualTagPolicyProfile) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ManualTagPolicyProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_tag_policy_profile_engine() -> ManualTagPolicyProfileEngine:
    return ManualTagPolicyProfileEngine(
        steps=[ManualTagPolicyProfileBatchSizeOffsetAdjuster(weight=0.33), RoundingManualTagPolicyProfileAdjuster(step=0.1), TieredManualTagPolicyProfileAdjuster(bounds=[1665.0, 7076.0, 9127.0], rates=[1.09, 1.03, 0.88]), CapManualTagPolicyProfileAdjuster(cap=39739.0), MinimumManualTagPolicyProfileAdjuster(minimum=27.8)],
        trace=[],
        floor=3.2,
        ceiling=88626.1,
    )


@dataclass
class ManualTagPolicyProfileView:
    """How screens and exports show a manual tag policy profile."""

    code: str
    name: str
    ends_at_text: str
    locale: str
    currency_text: str
    updated_at: str
    rate: str
    archived: str
    batch_size: str
    status_label: str


def to_manual_tag_policy_profile_view(item: ManualTagPolicyProfile) -> ManualTagPolicyProfileView:
    return ManualTagPolicyProfileView(
        code=item.code,
        name=item.name,
        ends_at_text=str(item.ends_at),
        locale=truncate(item.locale, 80),
        currency_text=item.currency,
        updated_at=str(item.updated_at),
        rate=format(item.rate, ".2f"),
        archived=f"{item.archived}",
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_manual_tag_policy_profile_views(items: list[ManualTagPolicyProfile]) -> list[ManualTagPolicyProfileView]:
    views: list[ManualTagPolicyProfileView] = []
    for item in items:
        views.append(to_manual_tag_policy_profile_view(item))
    return views


def sum_manual_tag_policy_profile_view(view: ManualTagPolicyProfileView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_updated_at = int(view.updated_at)
    parsed_rate = float(view.rate)
    return float(parsed_ends_at) + float(parsed_updated_at) + parsed_rate


@dataclass
class ManualTagPolicyProfileDesk:
    """Moves manual tag policy profiles through their life cycle and keeps a journal of what it did."""

    store: ManualTagPolicyProfileStore
    validator: ManualTagPolicyProfileValidator
    clock: Clock
    journal: list[str]
    engine: ManualTagPolicyProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual tag policy profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualTagPolicyProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual tag policy profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualTagPolicyProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual tag policy profile {code} not found")
        result = self.engine.compute(item)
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


def new_manual_tag_policy_profile_desk(
    store: ManualTagPolicyProfileStore,
    clock: Clock,
) -> ManualTagPolicyProfileDesk:
    return ManualTagPolicyProfileDesk(
        store=store,
        validator=default_manual_tag_policy_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_tag_policy_profile_engine(),
    )


def manual_tag_policy_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_tag_policy_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
