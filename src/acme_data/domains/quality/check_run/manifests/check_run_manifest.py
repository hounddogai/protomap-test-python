"""Check run manifests: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.proposal.global_expectation_proposal import (
    GlobalExpectationProposal,
    normalize_global_expectation_proposal_code,
)
from acme_data.domains.quality.quarantine.digest.adaptive_quarantine_digest import AdaptiveQuarantineDigest
from acme_data.domains.quality.quarantine.digest.quarantine_tier import quarantine_tier_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CheckRunManifestStatus(StrEnum):
    """Where a check run manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CheckRunManifest:
    """The record of a check run manifest and its current status."""

    code: str
    label: str
    category: str
    accuracy: float
    rate: float
    attributes: dict[str, str]
    unit: str
    visible: bool
    window_days: int
    status: CheckRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CheckRunManifestStatus) -> bool:
        match self.status:
            case CheckRunManifestStatus.DRAFT:
                match next_:
                    case CheckRunManifestStatus.PENDING | CheckRunManifestStatus.SUSPENDED:
                        return True
                return False
            case CheckRunManifestStatus.PENDING:
                match next_:
                    case CheckRunManifestStatus.ACTIVE | CheckRunManifestStatus.CLOSED:
                        return True
                return False
            case CheckRunManifestStatus.ACTIVE:
                return next_ == CheckRunManifestStatus.SUSPENDED or next_ == CheckRunManifestStatus.CLOSED
            case CheckRunManifestStatus.SUSPENDED:
                return next_ == CheckRunManifestStatus.CLOSED
        return False

    def move_to(self, next_: CheckRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(float(self.window_days) + self.accuracy, 2)

    def copy(self) -> CheckRunManifest:
        return CheckRunManifest(
            code=self.code,
            label=self.label,
            category=self.category,
            accuracy=self.accuracy,
            rate=self.rate,
            attributes=self.attributes,
            unit=self.unit,
            visible=self.visible,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_check_run_manifest(code: str, label: str) -> CheckRunManifest:
    """Starts a check run manifest in status draft."""
    return CheckRunManifest(
        code=code,
        label=label,
        category="",
        accuracy=0.0,
        rate=0.0,
        attributes={},
        unit="",
        visible=False,
        window_days=0,
        status=CheckRunManifestStatus.DRAFT,
    )


class CheckRunManifestRule(Protocol):
    """A rule a check run manifest must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunManifest) -> list[str]: ...


@dataclass
class CheckRunManifestRequiredLabelRule:
    message: str

    def check(self, item: CheckRunManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunManifestLabelLengthRule:
    max_length: int

    def check(self, item: CheckRunManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunManifestRequiredCodeRule:
    message: str

    def check(self, item: CheckRunManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunManifestCategoryLengthRule:
    max_length: int

    def check(self, item: CheckRunManifest) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunManifestRateRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunManifest) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class CheckRunManifestValidator:
    """Runs every rule of a check run manifest."""

    rules: list[CheckRunManifestRule]

    def validate(self, item: CheckRunManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_manifest_validator() -> CheckRunManifestValidator:
    return CheckRunManifestValidator(
        rules=[CheckRunManifestRequiredLabelRule(message="check run manifest needs a value"), CheckRunManifestLabelLengthRule(max_length=16), CheckRunManifestRequiredCodeRule(message="check run manifest needs this field"), CheckRunManifestCategoryLengthRule(max_length=3600), CheckRunManifestRateRangeRule(min=5.0, max=2369.4)],
    )


class CheckRunManifestStore(Protocol):
    """Keeps check run manifests by code."""

    def find(self, code: str) -> CheckRunManifest | None: ...

    def save(self, item: CheckRunManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunManifest]: ...


@dataclass
class MemoryCheckRunManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunManifest]
    order: list[str]

    def find(self, code: str) -> CheckRunManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunManifest) -> None:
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

    def list(self) -> list[CheckRunManifest]:
        out: list[CheckRunManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_manifest_store() -> CheckRunManifestStore:
    return MemoryCheckRunManifestStore(items={}, order=[])


@dataclass
class CachedCheckRunManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunManifestStore
    entries: dict[str, CheckRunManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunManifest]:
        return self.inner.list()


def new_cached_check_run_manifest_store(
    inner: MemoryCheckRunManifestStore,
    ttl: int,
    clock: Clock,
) -> CheckRunManifestStore:
    return CachedCheckRunManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunManifestQuery:
    """Selects check run manifests. Empty fields match all."""

    category: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunManifest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunManifest]) -> list[CheckRunManifest]:
        matched: list[CheckRunManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_manifests(store: CheckRunManifestStore, query: CheckRunManifestQuery) -> list[CheckRunManifest]:
    return query.apply(store.list())


@dataclass
class CheckRunManifestReport:
    """Totals of check run manifests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_check_run_manifest_report(
    title: str,
    items: list[CheckRunManifest],
    clock: Clock,
) -> CheckRunManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CheckRunManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CheckRunManifestCoordinator:
    """Moves check run manifests through their life cycle and keeps a journal of what it did."""

    store: CheckRunManifestStore
    validator: CheckRunManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunManifestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_check_run_manifest_coordinator(store: CheckRunManifestStore, clock: Clock) -> CheckRunManifestCoordinator:
    return CheckRunManifestCoordinator(
        store=store,
        validator=default_check_run_manifest_validator(),
        clock=clock,
        journal=[],
    )


def probe_check_run_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def check_run_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def check_run_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80606.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80606.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_expectation_proposals_for_manifest(items: list[GlobalExpectationProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_check_run_manifests_from_proposal(items: list[GlobalExpectationProposal]) -> list[CheckRunManifest]:
    out: list[CheckRunManifest] = []
    for item in items:
        derived = new_check_run_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_check_run_manifest(item: CheckRunManifest) -> str:
    return normalize_global_expectation_proposal_code(item.code)


def summarize_adaptive_quarantine_digests_for_manifest(items: list[AdaptiveQuarantineDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_check_run_manifests_from_digest(items: list[AdaptiveQuarantineDigest]) -> list[CheckRunManifest]:
    out: list[CheckRunManifest] = []
    for item in items:
        derived = new_check_run_manifest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_check_run_manifest(item: CheckRunManifest) -> str:
    return quarantine_tier_bucket(item.projected_exposure())
