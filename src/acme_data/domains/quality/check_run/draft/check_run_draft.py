"""Check run drafts: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CheckRunDraftStatus(StrEnum):
    """Where a check run draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CheckRunDraft:
    """One check run draft, with what the planners need to act on it."""

    code: str
    title: str
    bytes_scanned: int
    summary: str
    attempts: int
    owner_team: str
    budget: float
    archived: bool
    sample_rate: float
    status: CheckRunDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CheckRunDraftStatus) -> bool:
        match self.status:
            case CheckRunDraftStatus.NEW:
                match next_:
                    case CheckRunDraftStatus.RUNNING:
                        return True
                return False
            case CheckRunDraftStatus.QUEUED:
                return next_ == CheckRunDraftStatus.DONE
            case CheckRunDraftStatus.RUNNING:
                return next_ == CheckRunDraftStatus.FAILED
            case CheckRunDraftStatus.DONE:
                return next_ == CheckRunDraftStatus.FAILED
        return False

    def move_to(self, next_: CheckRunDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) + self.budget, 2)

    def copy(self) -> CheckRunDraft:
        return CheckRunDraft(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            summary=self.summary,
            attempts=self.attempts,
            owner_team=self.owner_team,
            budget=self.budget,
            archived=self.archived,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_check_run_draft(code: str, title: str) -> CheckRunDraft:
    """Starts a check run draft in status new."""
    return CheckRunDraft(
        code=code,
        title=title,
        bytes_scanned=0,
        summary="",
        attempts=0,
        owner_team="",
        budget=0.0,
        archived=False,
        sample_rate=0.0,
        status=CheckRunDraftStatus.NEW,
    )


class CheckRunDraftRule(Protocol):
    """A rule a check run draft must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunDraft) -> list[str]: ...


@dataclass
class CheckRunDraftBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunDraft) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunDraftSummaryLengthRule:
    max_length: int

    def check(self, item: CheckRunDraft) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunDraftAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunDraft) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunDraftArchivedGuardRule:
    limit: int

    def check(self, item: CheckRunDraft) -> list[str]:
        if item.archived and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while archived"]
        return []


@dataclass
class CheckRunDraftRequiredOwnerTeamRule:
    message: str

    def check(self, item: CheckRunDraft) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunDraftValidator:
    """Runs every rule of a check run draft."""

    rules: list[CheckRunDraftRule]

    def validate(self, item: CheckRunDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_draft_validator() -> CheckRunDraftValidator:
    return CheckRunDraftValidator(
        rules=[CheckRunDraftBytesScannedRangeRule(min=64, max=255), CheckRunDraftSummaryLengthRule(max_length=120), CheckRunDraftAttemptsRangeRule(min=16, max=1000), CheckRunDraftArchivedGuardRule(limit=80), CheckRunDraftRequiredOwnerTeamRule(message="check run draft needs a value")],
    )


class CheckRunDraftStore(Protocol):
    """Keeps check run drafts by code."""

    def find(self, code: str) -> CheckRunDraft | None: ...

    def save(self, item: CheckRunDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunDraft]: ...


@dataclass
class MemoryCheckRunDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunDraft]
    order: list[str]

    def find(self, code: str) -> CheckRunDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunDraft) -> None:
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

    def list(self) -> list[CheckRunDraft]:
        out: list[CheckRunDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_draft_store() -> CheckRunDraftStore:
    return MemoryCheckRunDraftStore(items={}, order=[])


@dataclass
class CachedCheckRunDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunDraftStore
    entries: dict[str, CheckRunDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunDraft]:
        return self.inner.list()


def new_cached_check_run_draft_store(inner: MemoryCheckRunDraftStore, ttl: int, clock: Clock) -> CheckRunDraftStore:
    return CachedCheckRunDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunDraftQuery:
    """Selects check run drafts. Empty fields match all."""

    owner_team: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunDraft) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunDraft]) -> list[CheckRunDraft]:
        matched: list[CheckRunDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_drafts(store: CheckRunDraftStore, query: CheckRunDraftQuery) -> list[CheckRunDraft]:
    return query.apply(store.list())


@dataclass
class CheckRunDraftView:
    """How screens and exports show a check run draft."""

    code: str
    title: str
    bytes_scanned: str
    summary_text: str
    attempts: str
    owner_team_text: str
    budget_text: str
    archived: str
    sample_rate: str
    status_label: str


def to_check_run_draft_view(item: CheckRunDraft) -> CheckRunDraftView:
    return CheckRunDraftView(
        code=item.code,
        title=truncate(item.title, 40),
        bytes_scanned=str(item.bytes_scanned),
        summary_text=truncate(item.summary, 40),
        attempts=str(item.attempts),
        owner_team_text=item.owner_team,
        budget_text=format(item.budget, ".2f"),
        archived=f"{item.archived}",
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_draft_views(items: list[CheckRunDraft]) -> list[CheckRunDraftView]:
    views: list[CheckRunDraftView] = []
    for item in items:
        views.append(to_check_run_draft_view(item))
    return views


def sum_check_run_draft_view(view: CheckRunDraftView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_attempts = int(view.attempts)
    parsed_budget = float(view.budget_text)
    return float(parsed_bytes_scanned) + float(parsed_attempts) + parsed_budget


@dataclass
class CheckRunDraftCoordinator:
    """Moves check run drafts through their life cycle and keeps a journal of what it did."""

    store: CheckRunDraftStore
    validator: CheckRunDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunDraftStatus.FAILED)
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


def new_check_run_draft_coordinator(store: CheckRunDraftStore, clock: Clock) -> CheckRunDraftCoordinator:
    return CheckRunDraftCoordinator(
        store=store,
        validator=default_check_run_draft_validator(),
        clock=clock,
        journal=[],
    )


def check_run_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def check_run_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def check_run_draft_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_check_run_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
