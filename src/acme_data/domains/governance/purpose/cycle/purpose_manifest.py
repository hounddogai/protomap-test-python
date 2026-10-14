"""Purpose manifests: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.draft.consent_cycle import ConsentCycle
from acme_data.domains.governance.consent.draft.consent_draft import classify_consent_draft
from acme_data.domains.governance.masking_rule.rule_schedule.scheduled_masking_rule_schedule import (
    ScheduledMaskingRuleSchedule,
    scheduled_masking_rule_schedule_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PurposeManifestStatus(StrEnum):
    """Where a purpose manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PurposeManifest:
    """A purpose manifest as the purpose team keeps it."""

    code: str
    title: str
    segment: str
    revision: int
    notes: str
    currency: str
    created_at: int
    schema_version: int
    retries: int
    duration_minutes: int
    status: PurposeManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PurposeManifestStatus) -> bool:
        match self.status:
            case PurposeManifestStatus.REQUESTED:
                return next_ == PurposeManifestStatus.GRANTED or next_ == PurposeManifestStatus.REVOKED
            case PurposeManifestStatus.GRANTED:
                return next_ == PurposeManifestStatus.REVOKED or next_ == PurposeManifestStatus.EXPIRED
            case PurposeManifestStatus.REVOKED:
                match next_:
                    case PurposeManifestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(float(self.revision) * float(self.schema_version), 2)

    def copy(self) -> PurposeManifest:
        return PurposeManifest(
            code=self.code,
            title=self.title,
            segment=self.segment,
            revision=self.revision,
            notes=self.notes,
            currency=self.currency,
            created_at=self.created_at,
            schema_version=self.schema_version,
            retries=self.retries,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_purpose_manifest(code: str, title: str) -> PurposeManifest:
    """Starts a purpose manifest in status requested."""
    return PurposeManifest(
        code=code,
        title=title,
        segment="",
        revision=0,
        notes="",
        currency="",
        created_at=0,
        schema_version=0,
        retries=0,
        duration_minutes=0,
        status=PurposeManifestStatus.REQUESTED,
    )


class PurposeManifestRule(Protocol):
    """A rule a purpose manifest must pass. Check returns its problems, or none."""

    def check(self, item: PurposeManifest) -> list[str]: ...


@dataclass
class PurposeManifestNotesLengthRule:
    max_length: int

    def check(self, item: PurposeManifest) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeManifestRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PurposeManifest) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class PurposeManifestCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PurposeManifest) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class PurposeManifestRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PurposeManifest) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeManifestRequiredTitleRule:
    message: str

    def check(self, item: PurposeManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeManifestValidator:
    """Runs every rule of a purpose manifest."""

    rules: list[PurposeManifestRule]

    def validate(self, item: PurposeManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_manifest_validator() -> PurposeManifestValidator:
    return PurposeManifestValidator(
        rules=[PurposeManifestNotesLengthRule(max_length=16), PurposeManifestRetriesRangeRule(min=120, max=255), PurposeManifestCreatedAtRangeRule(min=32, max=64), PurposeManifestRevisionRangeRule(min=80, max=255), PurposeManifestRequiredTitleRule(message="purpose manifest needs a value")],
    )


class PurposeManifestStore(Protocol):
    """Keeps purpose manifests by code."""

    def find(self, code: str) -> PurposeManifest | None: ...

    def save(self, item: PurposeManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeManifest]: ...


@dataclass
class MemoryPurposeManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeManifest]
    order: list[str]

    def find(self, code: str) -> PurposeManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeManifest) -> None:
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

    def list(self) -> list[PurposeManifest]:
        out: list[PurposeManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_manifest_store() -> PurposeManifestStore:
    return MemoryPurposeManifestStore(items={}, order=[])


@dataclass
class CachedPurposeManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeManifestStore
    entries: dict[str, PurposeManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeManifest]:
        return self.inner.list()


def new_cached_purpose_manifest_store(
    inner: MemoryPurposeManifestStore,
    ttl: int,
    clock: Clock,
) -> PurposeManifestStore:
    return CachedPurposeManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeManifestQuery:
    """Selects purpose manifests. Empty fields match all."""

    segment: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeManifest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeManifest]) -> list[PurposeManifest]:
        matched: list[PurposeManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_manifests(store: PurposeManifestStore, query: PurposeManifestQuery) -> list[PurposeManifest]:
    return query.apply(store.list())


@dataclass
class PurposeManifestReport:
    """Totals of purpose manifests by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_purpose_manifest_report(title: str, items: list[PurposeManifest], clock: Clock) -> PurposeManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return PurposeManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PurposeManifestManager:
    """Moves purpose manifests through their life cycle and keeps a journal of what it did."""

    store: PurposeManifestStore
    validator: PurposeManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeManifestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeManifestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_purpose_manifest_manager(store: PurposeManifestStore, clock: Clock) -> PurposeManifestManager:
    return PurposeManifestManager(
        store=store,
        validator=default_purpose_manifest_validator(),
        clock=clock,
        journal=[],
    )


def probe_purpose_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def purpose_manifest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_scheduled_masking_rule_schedules_for_manifest(
    items: list[ScheduledMaskingRuleSchedule],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_purpose_manifests_from_schedule(items: list[ScheduledMaskingRuleSchedule]) -> list[PurposeManifest]:
    out: list[PurposeManifest] = []
    for item in items:
        derived = new_purpose_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_purpose_manifest(item: PurposeManifest) -> str:
    return scheduled_masking_rule_schedule_bucket(item.projected_total())


def summarize_consent_cycles_for_manifest(items: list[ConsentCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_purpose_manifests_from_cycle(items: list[ConsentCycle]) -> list[PurposeManifest]:
    out: list[PurposeManifest] = []
    for item in items:
        derived = new_purpose_manifest(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_purpose_manifest(item: PurposeManifest) -> str:
    return classify_consent_draft(item.projected_total())
