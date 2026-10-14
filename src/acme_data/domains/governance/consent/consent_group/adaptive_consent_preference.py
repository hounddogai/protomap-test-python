"""Adaptive consent preferences: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveConsentPreferenceStatus(StrEnum):
    """Where a adaptive consent preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveConsentPreference:
    """A adaptive consent preference. Its code is unique within a tenant."""

    code: str
    label: str
    tags: list[str]
    pinned: bool
    active: bool
    title: str
    maximum: float
    contact_email: str
    phone: str
    floor_value: float
    status: AdaptiveConsentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConsentPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConsentPreferenceStatus) -> bool:
        match self.status:
            case AdaptiveConsentPreferenceStatus.REQUESTED:
                return next_ == AdaptiveConsentPreferenceStatus.REVOKED or next_ == AdaptiveConsentPreferenceStatus.EXPIRED
            case AdaptiveConsentPreferenceStatus.GRANTED:
                match next_:
                    case AdaptiveConsentPreferenceStatus.REVOKED:
                        return True
                return False
            case AdaptiveConsentPreferenceStatus.REVOKED:
                return next_ == AdaptiveConsentPreferenceStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveConsentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive consent preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(self.floor_value + self.maximum, 2)

    def copy(self) -> AdaptiveConsentPreference:
        return AdaptiveConsentPreference(
            code=self.code,
            label=self.label,
            tags=self.tags,
            pinned=self.pinned,
            active=self.active,
            title=self.title,
            maximum=self.maximum,
            contact_email=self.contact_email,
            phone=self.phone,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_consent_preference(code: str, label: str) -> AdaptiveConsentPreference:
    """Starts a adaptive consent preference in status requested."""
    return AdaptiveConsentPreference(
        code=code,
        label=label,
        tags=[],
        pinned=False,
        active=False,
        title="",
        maximum=0.0,
        contact_email="",
        phone="",
        floor_value=0.0,
        status=AdaptiveConsentPreferenceStatus.REQUESTED,
    )


class AdaptiveConsentPreferenceRule(Protocol):
    """A rule a adaptive consent preference must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveConsentPreference) -> list[str]: ...


@dataclass
class AdaptiveConsentPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsentPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsentPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsentPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsentPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsentPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsentPreferenceAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: AdaptiveConsentPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is above maximum"]
        return []


@dataclass
class AdaptiveConsentPreferenceRequiredContactEmailRule:
    message: str

    def check(self, item: AdaptiveConsentPreference) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConsentPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveConsentPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveConsentPreferenceValidator:
    """Runs every rule of a adaptive consent preference."""

    rules: list[AdaptiveConsentPreferenceRule]

    def validate(self, item: AdaptiveConsentPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveConsentPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveConsentPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_consent_preference_validator() -> AdaptiveConsentPreferenceValidator:
    return AdaptiveConsentPreferenceValidator(
        rules=[AdaptiveConsentPreferenceLabelLengthRule(max_length=1000), AdaptiveConsentPreferenceCodeLengthRule(max_length=120), AdaptiveConsentPreferenceTitleLengthRule(max_length=16), AdaptiveConsentPreferenceAllowedContactEmailRule(allowed=["default"]), AdaptiveConsentPreferenceRequiredContactEmailRule(message="adaptive consent preference needs this field"), AdaptiveConsentPreferenceCodePrefixRule(prefix="ACM")],
    )


class AdaptiveConsentPreferenceStore(Protocol):
    """Keeps adaptive consent preferences by code."""

    def find(self, code: str) -> AdaptiveConsentPreference | None: ...

    def save(self, item: AdaptiveConsentPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveConsentPreference]: ...


@dataclass
class MemoryAdaptiveConsentPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveConsentPreference]
    order: list[str]

    def find(self, code: str) -> AdaptiveConsentPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveConsentPreference) -> None:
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

    def list(self) -> list[AdaptiveConsentPreference]:
        out: list[AdaptiveConsentPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_consent_preference_store() -> AdaptiveConsentPreferenceStore:
    return MemoryAdaptiveConsentPreferenceStore(items={}, order=[])


@dataclass
class CachedAdaptiveConsentPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveConsentPreferenceStore
    entries: dict[str, AdaptiveConsentPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveConsentPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveConsentPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveConsentPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveConsentPreference]:
        return self.inner.list()


def new_cached_adaptive_consent_preference_store(
    inner: MemoryAdaptiveConsentPreferenceStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveConsentPreferenceStore:
    return CachedAdaptiveConsentPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveConsentPreferenceQuery:
    """Selects adaptive consent preferences. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveConsentPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveConsentPreference]) -> list[AdaptiveConsentPreference]:
        matched: list[AdaptiveConsentPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_consent_preferences(
    store: AdaptiveConsentPreferenceStore,
    query: AdaptiveConsentPreferenceQuery,
) -> list[AdaptiveConsentPreference]:
    return query.apply(store.list())


@dataclass
class AdaptiveConsentPreferenceService:
    """Moves adaptive consent preferences through their life cycle and keeps a journal of what it did."""

    store: AdaptiveConsentPreferenceStore
    validator: AdaptiveConsentPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive consent preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveConsentPreferenceStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive consent preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveConsentPreferenceStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_adaptive_consent_preference_service(
    store: AdaptiveConsentPreferenceStore,
    clock: Clock,
) -> AdaptiveConsentPreferenceService:
    return AdaptiveConsentPreferenceService(
        store=store,
        validator=default_adaptive_consent_preference_validator(),
        clock=clock,
        journal=[],
    )


def normalize_adaptive_consent_preference_code(code: str) -> str:
    """Puts a adaptive consent preference code in its canonical ACP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ACP-"):
        return clean
    return f"ACP-{clean.replace(' ', '-')}"


def probe_adaptive_consent_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-consent-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_consent_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
