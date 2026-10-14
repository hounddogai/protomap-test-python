"""Guardrail profiles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class GuardrailProfileStatus(StrEnum):
    """Where a guardrail profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GuardrailProfile:
    """A guardrail profile. Its code is unique within a tenant."""

    code: str
    label: str
    owner_id: str
    external_ref: str
    created_at: int
    updated_at: int
    archived: bool
    status: GuardrailProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GuardrailProfileStatus) -> bool:
        match self.status:
            case GuardrailProfileStatus.CREATED:
                return next_ == GuardrailProfileStatus.PUBLISHED
            case GuardrailProfileStatus.VALIDATED:
                return next_ == GuardrailProfileStatus.RETIRED
            case GuardrailProfileStatus.PUBLISHED:
                match next_:
                    case GuardrailProfileStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(float(self.created_at) * float(self.updated_at), 2)

    def copy(self) -> GuardrailProfile:
        return GuardrailProfile(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            external_ref=self.external_ref,
            created_at=self.created_at,
            updated_at=self.updated_at,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_guardrail_profile(code: str, label: str) -> GuardrailProfile:
    """Starts a guardrail profile in status created."""
    return GuardrailProfile(
        code=code,
        label=label,
        owner_id="",
        external_ref="",
        created_at=0,
        updated_at=0,
        archived=False,
        status=GuardrailProfileStatus.CREATED,
    )


class GuardrailProfileRule(Protocol):
    """A rule a guardrail profile must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailProfile) -> list[str]: ...


@dataclass
class GuardrailProfileAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GuardrailProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class GuardrailProfileCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailProfile) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class GuardrailProfileRequiredCodeRule:
    message: str

    def check(self, item: GuardrailProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailProfileRequiredLabelRule:
    message: str

    def check(self, item: GuardrailProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailProfileValidator:
    """Runs every rule of a guardrail profile."""

    rules: list[GuardrailProfileRule]

    def validate(self, item: GuardrailProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_profile_validator() -> GuardrailProfileValidator:
    return GuardrailProfileValidator(
        rules=[GuardrailProfileAllowedLabelRule(allowed=[]), GuardrailProfileCreatedAtRangeRule(min=16, max=120), GuardrailProfileRequiredCodeRule(message="guardrail profile needs this field"), GuardrailProfileRequiredLabelRule(message="guardrail profile needs an entry")],
    )


class GuardrailProfileStore(Protocol):
    """Keeps guardrail profiles by code."""

    def find(self, code: str) -> GuardrailProfile | None: ...

    def save(self, item: GuardrailProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailProfile]: ...


@dataclass
class MemoryGuardrailProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailProfile]
    order: list[str]

    def find(self, code: str) -> GuardrailProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailProfile) -> None:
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

    def list(self) -> list[GuardrailProfile]:
        out: list[GuardrailProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_profile_store() -> GuardrailProfileStore:
    return MemoryGuardrailProfileStore(items={}, order=[])


@dataclass
class CachedGuardrailProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailProfileStore
    entries: dict[str, GuardrailProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailProfile]:
        return self.inner.list()


def new_cached_guardrail_profile_store(
    inner: MemoryGuardrailProfileStore,
    ttl: int,
    clock: Clock,
) -> GuardrailProfileStore:
    return CachedGuardrailProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailProfileQuery:
    """Selects guardrail profiles. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailProfile]) -> list[GuardrailProfile]:
        matched: list[GuardrailProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_profiles(store: GuardrailProfileStore, query: GuardrailProfileQuery) -> list[GuardrailProfile]:
    return query.apply(store.list())


class GuardrailProfileFactor(Protocol):
    """One step of the guardrail profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailProfile, value: float) -> float: ...


@dataclass
class TieredGuardrailProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGuardrailProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGuardrailProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGuardrailProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailProfileEngine:
    """Runs the guardrail profile steps in order and keeps a trace of each."""

    steps: list[GuardrailProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GuardrailProfile) -> float:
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

    def evaluate_all(self, items: list[GuardrailProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_guardrail_profile_engine(flags: Registry) -> GuardrailProfileEngine:
    return GuardrailProfileEngine(
        steps=[TieredGuardrailProfileAdjuster(bounds=[3446.0, 8160.0], rates=[0.93, 0.91]), CapGuardrailProfileAdjuster(cap=1541.0), FlaggedGuardrailProfileAdjuster(flags=flags, flag="guardrail-profile-global", percent=5.8), PercentGuardrailProfileAdjuster(percent=-12.1)],
        trace=[],
        floor=3.2,
        ceiling=92921.4,
    )


@dataclass
class GuardrailProfileView:
    """How screens and exports show a guardrail profile."""

    code: str
    label: str
    owner_id: str
    external_ref_text: str
    created_at: str
    updated_at_text: str
    archived_text: str
    status_label: str


def to_guardrail_profile_view(item: GuardrailProfile) -> GuardrailProfileView:
    return GuardrailProfileView(
        code=item.code,
        label=truncate(item.label, 80),
        owner_id=truncate(item.owner_id, 80),
        external_ref_text=item.external_ref,
        created_at=str(item.created_at),
        updated_at_text=str(item.updated_at),
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_profile_views(items: list[GuardrailProfile]) -> list[GuardrailProfileView]:
    views: list[GuardrailProfileView] = []
    for item in items:
        views.append(to_guardrail_profile_view(item))
    return views


def sum_guardrail_profile_view(view: GuardrailProfileView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_created_at) + float(parsed_updated_at)


@dataclass
class GuardrailProfileService:
    """Moves guardrail profiles through their life cycle and keeps a journal of what it did."""

    store: GuardrailProfileStore
    validator: GuardrailProfileValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailProfileStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailProfileStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail profile {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_guardrail_profile_service(
    store: GuardrailProfileStore,
    clock: Clock,
    flags: Registry,
) -> GuardrailProfileService:
    return GuardrailProfileService(
        store=store,
        validator=default_guardrail_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_profile_engine(flags),
    )


def normalize_guardrail_profile_code(code: str) -> str:
    """Puts a guardrail profile code in its canonical GP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GP-"):
        return clean
    return f"GP-{clean.replace(' ', '-')}"


def guardrail_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def guardrail_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
