"""Legacy throttle agreements: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.override_item.backfill_mapping import BackfillMapping
from acme_data.domains.ingestion.backfill.override_item.backfill_override import backfill_override_bucket
from acme_data.domains.ingestion.connector.batched_connector_ledger.connector_notice import (
    ConnectorNotice,
    connector_notice_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyThrottleAgreementStatus(StrEnum):
    """Where a legacy throttle agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyThrottleAgreement:
    """A legacy throttle agreement. Its code is unique within a tenant."""

    code: str
    title: str
    name: str
    limit: int
    owner_team: str
    score: float
    accuracy: float
    country: str
    label: str
    active: bool
    status: LegacyThrottleAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyThrottleAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyThrottleAgreementStatus) -> bool:
        match self.status:
            case LegacyThrottleAgreementStatus.NEW:
                return next_ == LegacyThrottleAgreementStatus.QUEUED
            case LegacyThrottleAgreementStatus.QUEUED:
                return next_ == LegacyThrottleAgreementStatus.DONE or next_ == LegacyThrottleAgreementStatus.FAILED
            case LegacyThrottleAgreementStatus.RUNNING:
                match next_:
                    case LegacyThrottleAgreementStatus.DONE | LegacyThrottleAgreementStatus.FAILED:
                        return True
                return False
            case LegacyThrottleAgreementStatus.DONE:
                return next_ == LegacyThrottleAgreementStatus.FAILED
        return False

    def move_to(self, next_: LegacyThrottleAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy throttle agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy throttle agreement'} {self.code}"

    def projected_value(self) -> float:
        return round(self.accuracy - float(self.limit), 2)

    def copy(self) -> LegacyThrottleAgreement:
        return LegacyThrottleAgreement(
            code=self.code,
            title=self.title,
            name=self.name,
            limit=self.limit,
            owner_team=self.owner_team,
            score=self.score,
            accuracy=self.accuracy,
            country=self.country,
            label=self.label,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_throttle_agreement(code: str, title: str) -> LegacyThrottleAgreement:
    """Starts a legacy throttle agreement in status new."""
    return LegacyThrottleAgreement(
        code=code,
        title=title,
        name="",
        limit=0,
        owner_team="",
        score=0.0,
        accuracy=0.0,
        country="",
        label="",
        active=False,
        status=LegacyThrottleAgreementStatus.NEW,
    )


class LegacyThrottleAgreementRule(Protocol):
    """A rule a legacy throttle agreement must pass. Check returns its problems, or none."""

    def check(self, item: LegacyThrottleAgreement) -> list[str]: ...


@dataclass
class LegacyThrottleAgreementScoreRangeRule:
    min: float
    max: float

    def check(self, item: LegacyThrottleAgreement) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class LegacyThrottleAgreementTitleLengthRule:
    max_length: int

    def check(self, item: LegacyThrottleAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyThrottleAgreementOwnerTeamLengthRule:
    max_length: int

    def check(self, item: LegacyThrottleAgreement) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyThrottleAgreementCodeLengthRule:
    max_length: int

    def check(self, item: LegacyThrottleAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyThrottleAgreementValidator:
    """Runs every rule of a legacy throttle agreement."""

    rules: list[LegacyThrottleAgreementRule]

    def validate(self, item: LegacyThrottleAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyThrottleAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyThrottleAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_throttle_agreement_validator() -> LegacyThrottleAgreementValidator:
    return LegacyThrottleAgreementValidator(
        rules=[LegacyThrottleAgreementScoreRangeRule(min=9.2, max=2570.3), LegacyThrottleAgreementTitleLengthRule(max_length=86400), LegacyThrottleAgreementOwnerTeamLengthRule(max_length=80), LegacyThrottleAgreementCodeLengthRule(max_length=255)],
    )


class LegacyThrottleAgreementStore(Protocol):
    """Keeps legacy throttle agreements by code."""

    def find(self, code: str) -> LegacyThrottleAgreement | None: ...

    def save(self, item: LegacyThrottleAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyThrottleAgreement]: ...


@dataclass
class MemoryLegacyThrottleAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyThrottleAgreement]
    order: list[str]

    def find(self, code: str) -> LegacyThrottleAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyThrottleAgreement) -> None:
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

    def list(self) -> list[LegacyThrottleAgreement]:
        out: list[LegacyThrottleAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_throttle_agreement_store() -> LegacyThrottleAgreementStore:
    return MemoryLegacyThrottleAgreementStore(items={}, order=[])


@dataclass
class CachedLegacyThrottleAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyThrottleAgreementStore
    entries: dict[str, LegacyThrottleAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyThrottleAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyThrottleAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyThrottleAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyThrottleAgreement]:
        return self.inner.list()


def new_cached_legacy_throttle_agreement_store(
    inner: MemoryLegacyThrottleAgreementStore,
    ttl: int,
    clock: Clock,
) -> LegacyThrottleAgreementStore:
    return CachedLegacyThrottleAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyThrottleAgreementQuery:
    """Selects legacy throttle agreements. Empty fields match all."""

    owner_team: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyThrottleAgreement) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyThrottleAgreement]) -> list[LegacyThrottleAgreement]:
        matched: list[LegacyThrottleAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_throttle_agreements(
    store: LegacyThrottleAgreementStore,
    query: LegacyThrottleAgreementQuery,
) -> list[LegacyThrottleAgreement]:
    return query.apply(store.list())


@dataclass
class LegacyThrottleAgreementView:
    """How screens and exports show a legacy throttle agreement."""

    code: str
    title: str
    name_text: str
    limit: str
    owner_team: str
    score: str
    accuracy: str
    country: str
    label: str
    active: str
    status_label: str


def to_legacy_throttle_agreement_view(item: LegacyThrottleAgreement) -> LegacyThrottleAgreementView:
    return LegacyThrottleAgreementView(
        code=item.code,
        title=item.title,
        name_text=item.name,
        limit=str(item.limit),
        owner_team=item.owner_team,
        score=format(item.score, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        country=truncate(item.country, 80),
        label=truncate(item.label, 40),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_legacy_throttle_agreement_views(items: list[LegacyThrottleAgreement]) -> list[LegacyThrottleAgreementView]:
    views: list[LegacyThrottleAgreementView] = []
    for item in items:
        views.append(to_legacy_throttle_agreement_view(item))
    return views


def sum_legacy_throttle_agreement_view(view: LegacyThrottleAgreementView) -> float:
    parsed_limit = int(view.limit)
    parsed_score = float(view.score)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_limit) + parsed_score + parsed_accuracy


@dataclass
class LegacyThrottleAgreementWorkflow:
    """Moves legacy throttle agreements through their life cycle and keeps a journal of what it did."""

    store: LegacyThrottleAgreementStore
    validator: LegacyThrottleAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy throttle agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyThrottleAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy throttle agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyThrottleAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_legacy_throttle_agreement_workflow(
    store: LegacyThrottleAgreementStore,
    clock: Clock,
) -> LegacyThrottleAgreementWorkflow:
    return LegacyThrottleAgreementWorkflow(
        store=store,
        validator=default_legacy_throttle_agreement_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_throttle_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-throttle-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_throttle_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def legacy_throttle_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51476.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51476.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_throttle_agreement_code(code: str) -> str:
    """Puts a legacy throttle agreement code in its canonical LTA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTA-"):
        return clean
    return f"LTA-{clean.replace(' ', '-')}"


def summarize_connector_notices_for_agreement(items: list[ConnectorNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_legacy_throttle_agreements_from_notice(items: list[ConnectorNotice]) -> list[LegacyThrottleAgreement]:
    out: list[LegacyThrottleAgreement] = []
    for item in items:
        derived = new_legacy_throttle_agreement(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_legacy_throttle_agreement(item: LegacyThrottleAgreement) -> str:
    return connector_notice_bucket(item.projected_value())


def summarize_backfill_mappings_for_agreement(items: list[BackfillMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_legacy_throttle_agreements_from_mapping(items: list[BackfillMapping]) -> list[LegacyThrottleAgreement]:
    out: list[LegacyThrottleAgreement] = []
    for item in items:
        derived = new_legacy_throttle_agreement(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_legacy_throttle_agreement(item: LegacyThrottleAgreement) -> str:
    return backfill_override_bucket(item.projected_value())
