"""Analysis digests: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.targets.experiment_slot import normalize_experiment_slot_code
from acme_data.domains.experimentation.experiment.targets.experiment_tier import ExperimentTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AnalysisDigestStatus(StrEnum):
    """Where a analysis digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AnalysisDigest:
    """A analysis digest as the analysis team keeps it."""

    code: str
    label: str
    retries: int
    version: int
    revision: int
    currency: str
    status: AnalysisDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AnalysisDigestStatus) -> bool:
        match self.status:
            case AnalysisDigestStatus.PROPOSED:
                match next_:
                    case AnalysisDigestStatus.WITHDRAWN:
                        return True
                return False
            case AnalysisDigestStatus.APPROVED:
                match next_:
                    case AnalysisDigestStatus.REJECTED | AnalysisDigestStatus.WITHDRAWN:
                        return True
                return False
            case AnalysisDigestStatus.REJECTED:
                return next_ == AnalysisDigestStatus.WITHDRAWN
        return False

    def move_to(self, next_: AnalysisDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_volume(self) -> float:
        return round(float(self.version) * float(self.revision), 2)

    def copy(self) -> AnalysisDigest:
        return AnalysisDigest(
            code=self.code,
            label=self.label,
            retries=self.retries,
            version=self.version,
            revision=self.revision,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_analysis_digest(code: str, label: str) -> AnalysisDigest:
    """Starts a analysis digest in status proposed."""
    return AnalysisDigest(
        code=code,
        label=label,
        retries=0,
        version=0,
        revision=0,
        currency="",
        status=AnalysisDigestStatus.PROPOSED,
    )


class AnalysisDigestRule(Protocol):
    """A rule a analysis digest must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisDigest) -> list[str]: ...


@dataclass
class AnalysisDigestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AnalysisDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class AnalysisDigestRequiredCodeRule:
    message: str

    def check(self, item: AnalysisDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisDigestRequiredLabelRule:
    message: str

    def check(self, item: AnalysisDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisDigestValidator:
    """Runs every rule of a analysis digest."""

    rules: list[AnalysisDigestRule]

    def validate(self, item: AnalysisDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_digest_validator() -> AnalysisDigestValidator:
    return AnalysisDigestValidator(
        rules=[AnalysisDigestAllowedLabelRule(allowed=["scheduled"]), AnalysisDigestRequiredCodeRule(message="analysis digest needs a value"), AnalysisDigestRequiredLabelRule(message="analysis digest needs this field")],
    )


class AnalysisDigestStore(Protocol):
    """Keeps analysis digests by code."""

    def find(self, code: str) -> AnalysisDigest | None: ...

    def save(self, item: AnalysisDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisDigest]: ...


@dataclass
class MemoryAnalysisDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisDigest]
    order: list[str]

    def find(self, code: str) -> AnalysisDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisDigest) -> None:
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

    def list(self) -> list[AnalysisDigest]:
        out: list[AnalysisDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_digest_store() -> AnalysisDigestStore:
    return MemoryAnalysisDigestStore(items={}, order=[])


@dataclass
class CachedAnalysisDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisDigestStore
    entries: dict[str, AnalysisDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisDigest]:
        return self.inner.list()


def new_cached_analysis_digest_store(
    inner: MemoryAnalysisDigestStore,
    ttl: int,
    clock: Clock,
) -> AnalysisDigestStore:
    return CachedAnalysisDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisDigestQuery:
    """Selects analysis digests. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisDigest]) -> list[AnalysisDigest]:
        matched: list[AnalysisDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_digests(store: AnalysisDigestStore, query: AnalysisDigestQuery) -> list[AnalysisDigest]:
    return query.apply(store.list())


@dataclass
class AnalysisDigestView:
    """How screens and exports show a analysis digest."""

    code_text: str
    label: str
    retries: str
    version: str
    revision: str
    currency: str
    status_label: str


def to_analysis_digest_view(item: AnalysisDigest) -> AnalysisDigestView:
    return AnalysisDigestView(
        code_text=item.code,
        label=truncate(item.label, 40),
        retries=str(item.retries),
        version=str(item.version),
        revision=str(item.revision),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_analysis_digest_views(items: list[AnalysisDigest]) -> list[AnalysisDigestView]:
    views: list[AnalysisDigestView] = []
    for item in items:
        views.append(to_analysis_digest_view(item))
    return views


def sum_analysis_digest_view(view: AnalysisDigestView) -> float:
    parsed_retries = int(view.retries)
    parsed_version = int(view.version)
    parsed_revision = int(view.revision)
    return float(parsed_retries) + float(parsed_version) + float(parsed_revision)


@dataclass
class AnalysisDigestService:
    """Moves analysis digests through their life cycle and keeps a journal of what it did."""

    store: AnalysisDigestStore
    validator: AnalysisDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisDigestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisDigestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_analysis_digest_service(store: AnalysisDigestStore, clock: Clock) -> AnalysisDigestService:
    return AnalysisDigestService(
        store=store,
        validator=default_analysis_digest_validator(),
        clock=clock,
        journal=[],
    )


def analysis_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def analysis_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24701.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24701.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_analysis_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_analysis_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_experiment_tiers_for_digest(items: list[ExperimentTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_analysis_digests_from_tier(items: list[ExperimentTier]) -> list[AnalysisDigest]:
    out: list[AnalysisDigest] = []
    for item in items:
        derived = new_analysis_digest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_analysis_digest(item: AnalysisDigest) -> str:
    return normalize_experiment_slot_code(item.code)
