"""Manual replay digests: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.record_item.global_schema_record import normalize_global_schema_record_code
from acme_data.domains.streaming.schema.record_item.primary_schema_score import PrimarySchemaScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class ManualReplayDigestStatus(StrEnum):
    """Where a manual replay digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualReplayDigest:
    """One manual replay digest, with what the planners need to act on it."""

    code: str
    label: str
    attributes: dict[str, str]
    phone: str
    floor_value: float
    batch_size: int
    reviewer: str
    visible: bool
    grace_days: int
    external_ref: str
    status: ManualReplayDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualReplayDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualReplayDigestStatus) -> bool:
        match self.status:
            case ManualReplayDigestStatus.IDLE:
                return next_ == ManualReplayDigestStatus.READY or next_ == ManualReplayDigestStatus.DRAINING
            case ManualReplayDigestStatus.WARMING:
                return next_ == ManualReplayDigestStatus.READY or next_ == ManualReplayDigestStatus.DRAINING
            case ManualReplayDigestStatus.READY:
                return next_ == ManualReplayDigestStatus.DRAINING
            case ManualReplayDigestStatus.DRAINING:
                return next_ == ManualReplayDigestStatus.STOPPED
        return False

    def move_to(self, next_: ManualReplayDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual replay digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.floor_value + float(self.batch_size), 2)

    def copy(self) -> ManualReplayDigest:
        return ManualReplayDigest(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            phone=self.phone,
            floor_value=self.floor_value,
            batch_size=self.batch_size,
            reviewer=self.reviewer,
            visible=self.visible,
            grace_days=self.grace_days,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_replay_digest(code: str, label: str) -> ManualReplayDigest:
    """Starts a manual replay digest in status idle."""
    return ManualReplayDigest(
        code=code,
        label=label,
        attributes={},
        phone="",
        floor_value=0.0,
        batch_size=0,
        reviewer="",
        visible=False,
        grace_days=0,
        external_ref="",
        status=ManualReplayDigestStatus.IDLE,
    )


class ManualReplayDigestRule(Protocol):
    """A rule a manual replay digest must pass. Check returns its problems, or none."""

    def check(self, item: ManualReplayDigest) -> list[str]: ...


@dataclass
class ManualReplayDigestRequiredPhoneRule:
    message: str

    def check(self, item: ManualReplayDigest) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualReplayDigestRequiredCodeRule:
    message: str

    def check(self, item: ManualReplayDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualReplayDigestCodeLengthRule:
    max_length: int

    def check(self, item: ManualReplayDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualReplayDigestVisibleGuardRule:
    limit: float

    def check(self, item: ManualReplayDigest) -> list[str]:
        if item.visible and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while visible"]
        return []


@dataclass
class ManualReplayDigestAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: ManualReplayDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is too long"]
        return []


@dataclass
class ManualReplayDigestPhoneLengthRule:
    max_length: int

    def check(self, item: ManualReplayDigest) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualReplayDigestValidator:
    """Runs every rule of a manual replay digest."""

    rules: list[ManualReplayDigestRule]

    def validate(self, item: ManualReplayDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualReplayDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualReplayDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_replay_digest_validator() -> ManualReplayDigestValidator:
    return ManualReplayDigestValidator(
        rules=[ManualReplayDigestRequiredPhoneRule(message="manual replay digest needs a value"), ManualReplayDigestRequiredCodeRule(message="manual replay digest needs this field"), ManualReplayDigestCodeLengthRule(max_length=32), ManualReplayDigestVisibleGuardRule(limit=5.7), ManualReplayDigestAllowedExternalRefRule(allowed=["manual"]), ManualReplayDigestPhoneLengthRule(max_length=80)],
    )


class ManualReplayDigestStore(Protocol):
    """Keeps manual replay digests by code."""

    def find(self, code: str) -> ManualReplayDigest | None: ...

    def save(self, item: ManualReplayDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualReplayDigest]: ...


@dataclass
class MemoryManualReplayDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualReplayDigest]
    order: list[str]

    def find(self, code: str) -> ManualReplayDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualReplayDigest) -> None:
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

    def list(self) -> list[ManualReplayDigest]:
        out: list[ManualReplayDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_replay_digest_store() -> ManualReplayDigestStore:
    return MemoryManualReplayDigestStore(items={}, order=[])


@dataclass
class CachedManualReplayDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualReplayDigestStore
    entries: dict[str, ManualReplayDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualReplayDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualReplayDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualReplayDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualReplayDigest]:
        return self.inner.list()


def new_cached_manual_replay_digest_store(
    inner: MemoryManualReplayDigestStore,
    ttl: int,
    clock: Clock,
) -> ManualReplayDigestStore:
    return CachedManualReplayDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualReplayDigestQuery:
    """Selects manual replay digests. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualReplayDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualReplayDigest]) -> list[ManualReplayDigest]:
        matched: list[ManualReplayDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_replay_digests(
    store: ManualReplayDigestStore,
    query: ManualReplayDigestQuery,
) -> list[ManualReplayDigest]:
    return query.apply(store.list())


@dataclass
class ManualReplayDigestView:
    """How screens and exports show a manual replay digest."""

    code: str
    label: str
    phone: str
    floor_value: str
    batch_size_text: str
    reviewer: str
    visible: str
    grace_days: str
    external_ref: str
    status_label: str


def to_manual_replay_digest_view(item: ManualReplayDigest) -> ManualReplayDigestView:
    return ManualReplayDigestView(
        code=item.code,
        label=truncate(item.label, 40),
        phone=item.phone,
        floor_value=format(item.floor_value, ".2f"),
        batch_size_text=str(item.batch_size),
        reviewer=item.reviewer,
        visible=f"{item.visible}",
        grace_days=str(item.grace_days),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_manual_replay_digest_views(items: list[ManualReplayDigest]) -> list[ManualReplayDigestView]:
    views: list[ManualReplayDigestView] = []
    for item in items:
        views.append(to_manual_replay_digest_view(item))
    return views


def sum_manual_replay_digest_view(view: ManualReplayDigestView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_batch_size = int(view.batch_size_text)
    parsed_grace_days = int(view.grace_days)
    return parsed_floor_value + float(parsed_batch_size) + float(parsed_grace_days)


@dataclass
class ManualReplayDigestDesk:
    """Moves manual replay digests through their life cycle and keeps a journal of what it did."""

    store: ManualReplayDigestStore
    validator: ManualReplayDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual replay digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualReplayDigestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual replay digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualReplayDigestStatus.STOPPED)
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


def new_manual_replay_digest_desk(store: ManualReplayDigestStore, clock: Clock) -> ManualReplayDigestDesk:
    return ManualReplayDigestDesk(
        store=store,
        validator=default_manual_replay_digest_validator(),
        clock=clock,
        journal=[],
    )


def manual_replay_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classify_manual_replay_digest(score: float) -> str:
    """Names the band a manual replay digest score falls in."""
    if score < 23.5:
        return "minimal"
    if score < 56.6:
        return "ok"
    if score < 78.3:
        return "low"
    return "elevated"


def manual_replay_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60214.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60214.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_replay_digest_code(code: str) -> str:
    """Puts a manual replay digest code in its canonical MRD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRD-"):
        return clean
    return f"MRD-{clean.replace(' ', '-')}"


def summarize_primary_schema_scores_for_digest(items: list[PrimarySchemaScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_manual_replay_digests_from_score(items: list[PrimarySchemaScore]) -> list[ManualReplayDigest]:
    out: list[ManualReplayDigest] = []
    for item in items:
        derived = new_manual_replay_digest(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_manual_replay_digest(item: ManualReplayDigest) -> str:
    return normalize_global_schema_record_code(item.code)
