"""Profile quotas: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ProfileQuotaStatus(StrEnum):
    """Where a profile quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ProfileQuota:
    """One profile quota, with what the planners need to act on it."""

    code: str
    name: str
    attempts: int
    expires_at: int
    feature_name: str
    segment: str
    phone: str
    limit: int
    attributes: dict[str, str]
    locale: str
    revision: int
    status: ProfileQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ProfileQuotaStatus) -> bool:
        match self.status:
            case ProfileQuotaStatus.OPEN:
                match next_:
                    case ProfileQuotaStatus.REOPENED:
                        return True
                return False
            case ProfileQuotaStatus.IN_REVIEW:
                return next_ == ProfileQuotaStatus.RESOLVED
            case ProfileQuotaStatus.RESOLVED:
                match next_:
                    case ProfileQuotaStatus.REOPENED | ProfileQuotaStatus.ARCHIVED:
                        return True
                return False
            case ProfileQuotaStatus.REOPENED:
                match next_:
                    case ProfileQuotaStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.expires_at) * float(self.attempts), 2)

    def copy(self) -> ProfileQuota:
        return ProfileQuota(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            expires_at=self.expires_at,
            feature_name=self.feature_name,
            segment=self.segment,
            phone=self.phone,
            limit=self.limit,
            attributes=self.attributes,
            locale=self.locale,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_profile_quota(code: str, name: str) -> ProfileQuota:
    """Starts a profile quota in status open."""
    return ProfileQuota(
        code=code,
        name=name,
        attempts=0,
        expires_at=0,
        feature_name="",
        segment="",
        phone="",
        limit=0,
        attributes={},
        locale="",
        revision=0,
        status=ProfileQuotaStatus.OPEN,
    )


class ProfileQuotaRule(Protocol):
    """A rule a profile quota must pass. Check returns its problems, or none."""

    def check(self, item: ProfileQuota) -> list[str]: ...


@dataclass
class ProfileQuotaRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ProfileQuota) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileQuotaAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ProfileQuota) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileQuotaRequiredNameRule:
    message: str

    def check(self, item: ProfileQuota) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileQuotaFeatureNameLengthRule:
    max_length: int

    def check(self, item: ProfileQuota) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileQuotaValidator:
    """Runs every rule of a profile quota."""

    rules: list[ProfileQuotaRule]

    def validate(self, item: ProfileQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_quota_validator() -> ProfileQuotaValidator:
    return ProfileQuotaValidator(
        rules=[ProfileQuotaRevisionRangeRule(min=16, max=120), ProfileQuotaAttemptsRangeRule(min=32, max=255), ProfileQuotaRequiredNameRule(message="profile quota needs an entry"), ProfileQuotaFeatureNameLengthRule(max_length=120)],
    )


class ProfileQuotaStore(Protocol):
    """Keeps profile quotas by code."""

    def find(self, code: str) -> ProfileQuota | None: ...

    def save(self, item: ProfileQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileQuota]: ...


@dataclass
class MemoryProfileQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileQuota]
    order: list[str]

    def find(self, code: str) -> ProfileQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileQuota) -> None:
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

    def list(self) -> list[ProfileQuota]:
        out: list[ProfileQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_quota_store() -> ProfileQuotaStore:
    return MemoryProfileQuotaStore(items={}, order=[])


@dataclass
class CachedProfileQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileQuotaStore
    entries: dict[str, ProfileQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileQuota]:
        return self.inner.list()


def new_cached_profile_quota_store(inner: MemoryProfileQuotaStore, ttl: int, clock: Clock) -> ProfileQuotaStore:
    return CachedProfileQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileQuotaQuery:
    """Selects profile quotas. Empty fields match all."""

    segment: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileQuota) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileQuota]) -> list[ProfileQuota]:
        matched: list[ProfileQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_quotas(store: ProfileQuotaStore, query: ProfileQuotaQuery) -> list[ProfileQuota]:
    return query.apply(store.list())


class ProfileQuotaFactor(Protocol):
    """One step of the profile quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileQuota, value: float) -> float: ...


@dataclass
class CapProfileQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumProfileQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingProfileQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ProfileQuotaEngine:
    """Runs the profile quota steps in order and keeps a trace of each."""

    steps: list[ProfileQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ProfileQuota) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ProfileQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_profile_quota_engine() -> ProfileQuotaEngine:
    return ProfileQuotaEngine(
        steps=[CapProfileQuotaAdjuster(cap=3752.0), MinimumProfileQuotaAdjuster(minimum=27.3), RoundingProfileQuotaAdjuster(step=0.25)],
        trace=[],
        floor=1.5,
        ceiling=94460.2,
    )


@dataclass
class ProfileQuotaView:
    """How screens and exports show a profile quota."""

    code: str
    name: str
    attempts_text: str
    expires_at: str
    feature_name_text: str
    segment: str
    phone: str
    limit_text: str
    locale_text: str
    revision_text: str
    status_label: str


def to_profile_quota_view(item: ProfileQuota) -> ProfileQuotaView:
    return ProfileQuotaView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 64),
        attempts_text=str(item.attempts),
        expires_at=str(item.expires_at),
        feature_name_text=truncate(item.feature_name, 80),
        segment=item.segment,
        phone=item.phone,
        limit_text=str(item.limit),
        locale_text=truncate(item.locale, 120),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_profile_quota_views(items: list[ProfileQuota]) -> list[ProfileQuotaView]:
    views: list[ProfileQuotaView] = []
    for item in items:
        views.append(to_profile_quota_view(item))
    return views


def sum_profile_quota_view(view: ProfileQuotaView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_expires_at = int(view.expires_at)
    parsed_limit = int(view.limit_text)
    return float(parsed_attempts) + float(parsed_expires_at) + float(parsed_limit)


@dataclass
class ProfileQuotaManager:
    """Moves profile quotas through their life cycle and keeps a journal of what it did."""

    store: ProfileQuotaStore
    validator: ProfileQuotaValidator
    clock: Clock
    journal: list[str]
    engine: ProfileQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileQuotaStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileQuotaStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile quota {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_profile_quota_manager(store: ProfileQuotaStore, clock: Clock) -> ProfileQuotaManager:
    return ProfileQuotaManager(
        store=store,
        validator=default_profile_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_quota_engine(),
    )


def profile_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_profile_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_profile_quota_code(code: str) -> str:
    """Puts a profile quota code in its canonical PQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PQ-"):
        return clean
    return f"PQ-{clean.replace(' ', '-')}"


def profile_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
