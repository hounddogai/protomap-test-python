"""Manual profile proposals: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.score.default_quarantine_score import DefaultQuarantineScore
from acme_data.domains.quality.quarantine.score.global_quarantine_rollup import (
    normalize_global_quarantine_rollup_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualProfileProposalStatus(StrEnum):
    """Where a manual profile proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualProfileProposal:
    """A manual profile proposal as the profile team keeps it."""

    code: str
    name: str
    reviewer: str
    created_at: int
    weight: float
    grace_days: int
    drift: float
    owner_id: str
    schema_version: int
    version: int
    notes: str
    status: ManualProfileProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualProfileProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualProfileProposalStatus) -> bool:
        match self.status:
            case ManualProfileProposalStatus.REQUESTED:
                match next_:
                    case ManualProfileProposalStatus.EXPIRED:
                        return True
                return False
            case ManualProfileProposalStatus.GRANTED:
                return next_ == ManualProfileProposalStatus.REVOKED or next_ == ManualProfileProposalStatus.EXPIRED
            case ManualProfileProposalStatus.REVOKED:
                return next_ == ManualProfileProposalStatus.EXPIRED
        return False

    def move_to(self, next_: ManualProfileProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual profile proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(self.weight * float(self.version), 2)

    def copy(self) -> ManualProfileProposal:
        return ManualProfileProposal(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            created_at=self.created_at,
            weight=self.weight,
            grace_days=self.grace_days,
            drift=self.drift,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            version=self.version,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_profile_proposal(code: str, name: str) -> ManualProfileProposal:
    """Starts a manual profile proposal in status requested."""
    return ManualProfileProposal(
        code=code,
        name=name,
        reviewer="",
        created_at=0,
        weight=0.0,
        grace_days=0,
        drift=0.0,
        owner_id="",
        schema_version=0,
        version=0,
        notes="",
        status=ManualProfileProposalStatus.REQUESTED,
    )


class ManualProfileProposalRule(Protocol):
    """A rule a manual profile proposal must pass. Check returns its problems, or none."""

    def check(self, item: ManualProfileProposal) -> list[str]: ...


@dataclass
class ManualProfileProposalGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualProfileProposal) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualProfileProposalAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualProfileProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class ManualProfileProposalOwnerIdLengthRule:
    max_length: int

    def check(self, item: ManualProfileProposal) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualProfileProposalCodePrefixRule:
    prefix: str

    def check(self, item: ManualProfileProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualProfileProposalDriftRangeRule:
    min: float
    max: float

    def check(self, item: ManualProfileProposal) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class ManualProfileProposalValidator:
    """Runs every rule of a manual profile proposal."""

    rules: list[ManualProfileProposalRule]

    def validate(self, item: ManualProfileProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualProfileProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualProfileProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_profile_proposal_validator() -> ManualProfileProposalValidator:
    return ManualProfileProposalValidator(
        rules=[ManualProfileProposalGraceDaysRangeRule(min=32, max=255), ManualProfileProposalAllowedCodeRule(allowed=["default"]), ManualProfileProposalOwnerIdLengthRule(max_length=120), ManualProfileProposalCodePrefixRule(prefix="REF"), ManualProfileProposalDriftRangeRule(min=4.1, max=4175.2)],
    )


class ManualProfileProposalStore(Protocol):
    """Keeps manual profile proposals by code."""

    def find(self, code: str) -> ManualProfileProposal | None: ...

    def save(self, item: ManualProfileProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualProfileProposal]: ...


@dataclass
class MemoryManualProfileProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualProfileProposal]
    order: list[str]

    def find(self, code: str) -> ManualProfileProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualProfileProposal) -> None:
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

    def list(self) -> list[ManualProfileProposal]:
        out: list[ManualProfileProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_profile_proposal_store() -> ManualProfileProposalStore:
    return MemoryManualProfileProposalStore(items={}, order=[])


@dataclass
class CachedManualProfileProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualProfileProposalStore
    entries: dict[str, ManualProfileProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualProfileProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualProfileProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualProfileProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualProfileProposal]:
        return self.inner.list()


def new_cached_manual_profile_proposal_store(
    inner: MemoryManualProfileProposalStore,
    ttl: int,
    clock: Clock,
) -> ManualProfileProposalStore:
    return CachedManualProfileProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualProfileProposalQuery:
    """Selects manual profile proposals. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualProfileProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualProfileProposal]) -> list[ManualProfileProposal]:
        matched: list[ManualProfileProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_profile_proposals(
    store: ManualProfileProposalStore,
    query: ManualProfileProposalQuery,
) -> list[ManualProfileProposal]:
    return query.apply(store.list())


@dataclass
class ManualProfileProposalView:
    """How screens and exports show a manual profile proposal."""

    code_text: str
    name: str
    reviewer_text: str
    created_at_text: str
    weight_text: str
    grace_days_text: str
    drift_text: str
    owner_id_text: str
    schema_version: str
    version_text: str
    notes: str
    status_label: str


def to_manual_profile_proposal_view(item: ManualProfileProposal) -> ManualProfileProposalView:
    return ManualProfileProposalView(
        code_text=item.code,
        name=item.name,
        reviewer_text=item.reviewer,
        created_at_text=str(item.created_at),
        weight_text=format(item.weight, ".2f"),
        grace_days_text=str(item.grace_days),
        drift_text=format(item.drift, ".2f"),
        owner_id_text=item.owner_id,
        schema_version=str(item.schema_version),
        version_text=str(item.version),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_manual_profile_proposal_views(items: list[ManualProfileProposal]) -> list[ManualProfileProposalView]:
    views: list[ManualProfileProposalView] = []
    for item in items:
        views.append(to_manual_profile_proposal_view(item))
    return views


def sum_manual_profile_proposal_view(view: ManualProfileProposalView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_weight = float(view.weight_text)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_created_at) + parsed_weight + float(parsed_grace_days)


@dataclass
class ManualProfileProposalManager:
    """Moves manual profile proposals through their life cycle and keeps a journal of what it did."""

    store: ManualProfileProposalStore
    validator: ManualProfileProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual profile proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualProfileProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual profile proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualProfileProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_manual_profile_proposal_manager(
    store: ManualProfileProposalStore,
    clock: Clock,
) -> ManualProfileProposalManager:
    return ManualProfileProposalManager(
        store=store,
        validator=default_manual_profile_proposal_validator(),
        clock=clock,
        journal=[],
    )


def classify_manual_profile_proposal(score: float) -> str:
    """Names the band a manual profile proposal score falls in."""
    if score < 7.4:
        return "high"
    if score < 22.3:
        return "minimal"
    if score < 37.3:
        return "medium"
    if score < 53.6:
        return "elevated"
    return "watch"


def manual_profile_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_default_quarantine_scores_for_proposal(items: list[DefaultQuarantineScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_manual_profile_proposals_from_score(items: list[DefaultQuarantineScore]) -> list[ManualProfileProposal]:
    out: list[ManualProfileProposal] = []
    for item in items:
        derived = new_manual_profile_proposal(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_manual_profile_proposal(item: ManualProfileProposal) -> str:
    return normalize_global_quarantine_rollup_code(item.code)
