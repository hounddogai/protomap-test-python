"""Pending tag policy preferences: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingTagPolicyPreferenceStatus(StrEnum):
    """Where a pending tag policy preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingTagPolicyPreference:
    """A pending tag policy preference. Its code is unique within a tenant."""

    code: str
    label: str
    minimum: float
    rate: float
    feature_name: str
    limit: int
    score: float
    checksum: str
    contact_email: str
    notes: str
    quantity: int
    status: PendingTagPolicyPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingTagPolicyPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingTagPolicyPreferenceStatus) -> bool:
        match self.status:
            case PendingTagPolicyPreferenceStatus.IDLE:
                return next_ == PendingTagPolicyPreferenceStatus.WARMING or next_ == PendingTagPolicyPreferenceStatus.DRAINING
            case PendingTagPolicyPreferenceStatus.WARMING:
                return next_ == PendingTagPolicyPreferenceStatus.STOPPED
            case PendingTagPolicyPreferenceStatus.READY:
                return next_ == PendingTagPolicyPreferenceStatus.DRAINING
            case PendingTagPolicyPreferenceStatus.DRAINING:
                match next_:
                    case PendingTagPolicyPreferenceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingTagPolicyPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending tag policy preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending tag policy preference'} {self.code}"

    def projected_load(self) -> float:
        return round(self.minimum * self.score, 2)

    def copy(self) -> PendingTagPolicyPreference:
        return PendingTagPolicyPreference(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            rate=self.rate,
            feature_name=self.feature_name,
            limit=self.limit,
            score=self.score,
            checksum=self.checksum,
            contact_email=self.contact_email,
            notes=self.notes,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_tag_policy_preference(code: str, label: str) -> PendingTagPolicyPreference:
    """Starts a pending tag policy preference in status idle."""
    return PendingTagPolicyPreference(
        code=code,
        label=label,
        minimum=0.0,
        rate=0.0,
        feature_name="",
        limit=0,
        score=0.0,
        checksum="",
        contact_email="",
        notes="",
        quantity=0,
        status=PendingTagPolicyPreferenceStatus.IDLE,
    )


class PendingTagPolicyPreferenceRule(Protocol):
    """A rule a pending tag policy preference must pass. Check returns its problems, or none."""

    def check(self, item: PendingTagPolicyPreference) -> list[str]: ...


@dataclass
class PendingTagPolicyPreferenceRequiredChecksumRule:
    message: str

    def check(self, item: PendingTagPolicyPreference) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTagPolicyPreferenceRequiredLabelRule:
    message: str

    def check(self, item: PendingTagPolicyPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTagPolicyPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: PendingTagPolicyPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTagPolicyPreferenceChecksumLengthRule:
    max_length: int

    def check(self, item: PendingTagPolicyPreference) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTagPolicyPreferenceLimitRangeRule:
    min: int
    max: int

    def check(self, item: PendingTagPolicyPreference) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PendingTagPolicyPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: PendingTagPolicyPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTagPolicyPreferenceValidator:
    """Runs every rule of a pending tag policy preference."""

    rules: list[PendingTagPolicyPreferenceRule]

    def validate(self, item: PendingTagPolicyPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingTagPolicyPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingTagPolicyPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_tag_policy_preference_validator() -> PendingTagPolicyPreferenceValidator:
    return PendingTagPolicyPreferenceValidator(
        rules=[PendingTagPolicyPreferenceRequiredChecksumRule(message="pending tag policy preference needs a value"), PendingTagPolicyPreferenceRequiredLabelRule(message="pending tag policy preference needs a value"), PendingTagPolicyPreferenceLabelLengthRule(max_length=120), PendingTagPolicyPreferenceChecksumLengthRule(max_length=3600), PendingTagPolicyPreferenceLimitRangeRule(min=32, max=255), PendingTagPolicyPreferenceCodeLengthRule(max_length=3600)],
    )


class PendingTagPolicyPreferenceStore(Protocol):
    """Keeps pending tag policy preferences by code."""

    def find(self, code: str) -> PendingTagPolicyPreference | None: ...

    def save(self, item: PendingTagPolicyPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingTagPolicyPreference]: ...


@dataclass
class MemoryPendingTagPolicyPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingTagPolicyPreference]
    order: list[str]

    def find(self, code: str) -> PendingTagPolicyPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingTagPolicyPreference) -> None:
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

    def list(self) -> list[PendingTagPolicyPreference]:
        out: list[PendingTagPolicyPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_tag_policy_preference_store() -> PendingTagPolicyPreferenceStore:
    return MemoryPendingTagPolicyPreferenceStore(items={}, order=[])


@dataclass
class CachedPendingTagPolicyPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingTagPolicyPreferenceStore
    entries: dict[str, PendingTagPolicyPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingTagPolicyPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingTagPolicyPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingTagPolicyPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingTagPolicyPreference]:
        return self.inner.list()


def new_cached_pending_tag_policy_preference_store(
    inner: MemoryPendingTagPolicyPreferenceStore,
    ttl: int,
    clock: Clock,
) -> PendingTagPolicyPreferenceStore:
    return CachedPendingTagPolicyPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingTagPolicyPreferenceQuery:
    """Selects pending tag policy preferences. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingTagPolicyPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingTagPolicyPreference]) -> list[PendingTagPolicyPreference]:
        matched: list[PendingTagPolicyPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_tag_policy_preferences(
    store: PendingTagPolicyPreferenceStore,
    query: PendingTagPolicyPreferenceQuery,
) -> list[PendingTagPolicyPreference]:
    return query.apply(store.list())


@dataclass
class PendingTagPolicyPreferenceDesk:
    """Moves pending tag policy preferences through their life cycle and keeps a journal of what it did."""

    store: PendingTagPolicyPreferenceStore
    validator: PendingTagPolicyPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending tag policy preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingTagPolicyPreferenceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending tag policy preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingTagPolicyPreferenceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_pending_tag_policy_preference_desk(
    store: PendingTagPolicyPreferenceStore,
    clock: Clock,
) -> PendingTagPolicyPreferenceDesk:
    return PendingTagPolicyPreferenceDesk(
        store=store,
        validator=default_pending_tag_policy_preference_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_tag_policy_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-tag-policy-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_tag_policy_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_pending_tag_policy_preference_code(code: str) -> str:
    """Puts a pending tag policy preference code in its canonical PTPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PTPP-"):
        return clean
    return f"PTPP-{clean.replace(' ', '-')}"


def pending_tag_policy_preference_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
