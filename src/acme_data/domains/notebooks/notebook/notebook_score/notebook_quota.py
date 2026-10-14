"""Notebook quotas: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.batch.legacy_snapshot_batch import LegacySnapshotBatch
from acme_data.domains.notebooks.snapshot.batch.weighted_snapshot_profile import weighted_snapshot_profile_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookQuotaStatus(StrEnum):
    """Where a notebook quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class NotebookQuota:
    """The record of a notebook quota and its current status."""

    code: str
    title: str
    external_ref: str
    dataset_id: str
    phone: str
    job_id: str
    created_at: int
    cost: float
    status: NotebookQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: NotebookQuotaStatus) -> bool:
        match self.status:
            case NotebookQuotaStatus.OPEN:
                return next_ == NotebookQuotaStatus.RESOLVED
            case NotebookQuotaStatus.IN_REVIEW:
                return next_ == NotebookQuotaStatus.ARCHIVED
            case NotebookQuotaStatus.RESOLVED:
                return next_ == NotebookQuotaStatus.ARCHIVED
            case NotebookQuotaStatus.REOPENED:
                return next_ == NotebookQuotaStatus.ARCHIVED
        return False

    def move_to(self, next_: NotebookQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.cost * float(self.created_at), 2)

    def copy(self) -> NotebookQuota:
        return NotebookQuota(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            dataset_id=self.dataset_id,
            phone=self.phone,
            job_id=self.job_id,
            created_at=self.created_at,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_quota(code: str, title: str) -> NotebookQuota:
    """Starts a notebook quota in status open."""
    return NotebookQuota(
        code=code,
        title=title,
        external_ref="",
        dataset_id="",
        phone="",
        job_id="",
        created_at=0,
        cost=0.0,
        status=NotebookQuotaStatus.OPEN,
    )


class NotebookQuotaRule(Protocol):
    """A rule a notebook quota must pass. Check returns its problems, or none."""

    def check(self, item: NotebookQuota) -> list[str]: ...


@dataclass
class NotebookQuotaRequiredDatasetIdRule:
    message: str

    def check(self, item: NotebookQuota) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookQuotaDatasetIdLengthRule:
    max_length: int

    def check(self, item: NotebookQuota) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookQuotaRequiredExternalRefRule:
    message: str

    def check(self, item: NotebookQuota) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookQuotaRequiredCodeRule:
    message: str

    def check(self, item: NotebookQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookQuotaTitleLengthRule:
    max_length: int

    def check(self, item: NotebookQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookQuotaAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: NotebookQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is stale"]
        return []


@dataclass
class NotebookQuotaValidator:
    """Runs every rule of a notebook quota."""

    rules: list[NotebookQuotaRule]

    def validate(self, item: NotebookQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_quota_validator() -> NotebookQuotaValidator:
    return NotebookQuotaValidator(
        rules=[NotebookQuotaRequiredDatasetIdRule(message="notebook quota needs an entry"), NotebookQuotaDatasetIdLengthRule(max_length=86400), NotebookQuotaRequiredExternalRefRule(message="notebook quota needs a value"), NotebookQuotaRequiredCodeRule(message="notebook quota needs an entry"), NotebookQuotaTitleLengthRule(max_length=86400), NotebookQuotaAllowedJobIdRule(allowed=["fallback", "capped", "primary"])],
    )


class NotebookQuotaStore(Protocol):
    """Keeps notebook quotas by code."""

    def find(self, code: str) -> NotebookQuota | None: ...

    def save(self, item: NotebookQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookQuota]: ...


@dataclass
class MemoryNotebookQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookQuota]
    order: list[str]

    def find(self, code: str) -> NotebookQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookQuota) -> None:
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

    def list(self) -> list[NotebookQuota]:
        out: list[NotebookQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_quota_store() -> NotebookQuotaStore:
    return MemoryNotebookQuotaStore(items={}, order=[])


@dataclass
class CachedNotebookQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookQuotaStore
    entries: dict[str, NotebookQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookQuota]:
        return self.inner.list()


def new_cached_notebook_quota_store(inner: MemoryNotebookQuotaStore, ttl: int, clock: Clock) -> NotebookQuotaStore:
    return CachedNotebookQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookQuotaQuery:
    """Selects notebook quotas. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookQuota]) -> list[NotebookQuota]:
        matched: list[NotebookQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_quotas(store: NotebookQuotaStore, query: NotebookQuotaQuery) -> list[NotebookQuota]:
    return query.apply(store.list())


@dataclass
class NotebookQuotaReport:
    """Totals of notebook quotas by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_notebook_quota_report(title: str, items: list[NotebookQuota], clock: Clock) -> NotebookQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return NotebookQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class NotebookQuotaWorkflow:
    """Moves notebook quotas through their life cycle and keeps a journal of what it did."""

    store: NotebookQuotaStore
    validator: NotebookQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookQuotaStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookQuotaStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_notebook_quota_workflow(store: NotebookQuotaStore, clock: Clock) -> NotebookQuotaWorkflow:
    return NotebookQuotaWorkflow(store=store, validator=default_notebook_quota_validator(), clock=clock, journal=[])


def classify_notebook_quota(score: float) -> str:
    """Names the band a notebook quota score falls in."""
    if score < 6.3:
        return "watch"
    if score < 11.7:
        return "medium"
    if score < 26.3:
        return "elevated"
    if score < 66.1:
        return "minimal"
    return "ok"


def normalize_notebook_quota_code(code: str) -> str:
    """Puts a notebook quota code in its canonical NQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NQ-"):
        return clean
    return f"NQ-{clean.replace(' ', '-')}"


def probe_notebook_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def notebook_quota_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_legacy_snapshot_batches_for_quota(items: list[LegacySnapshotBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_notebook_quotas_from_batch(items: list[LegacySnapshotBatch]) -> list[NotebookQuota]:
    out: list[NotebookQuota] = []
    for item in items:
        derived = new_notebook_quota(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_notebook_quota(item: NotebookQuota) -> float:
    return weighted_snapshot_profile_weight(7, True)
