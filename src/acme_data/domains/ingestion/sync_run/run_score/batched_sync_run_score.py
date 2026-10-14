"""Batched sync run scores: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.estimate.pending_cursor_estimate import classify_pending_cursor_estimate
from acme_data.domains.ingestion.cursor.estimate.primary_cursor_threshold import PrimaryCursorThreshold
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedSyncRunScoreStatus(StrEnum):
    """Where a batched sync run score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedSyncRunScore:
    """A batched sync run score as the sync run team keeps it."""

    code: str
    title: str
    rate: float
    limit: int
    ends_at: int
    starts_at: int
    quantity: int
    sequence: int
    tags: list[str]
    status: BatchedSyncRunScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedSyncRunScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedSyncRunScoreStatus) -> bool:
        match self.status:
            case BatchedSyncRunScoreStatus.DRAFT:
                return next_ == BatchedSyncRunScoreStatus.CLOSED
            case BatchedSyncRunScoreStatus.PENDING:
                return next_ == BatchedSyncRunScoreStatus.SUSPENDED or next_ == BatchedSyncRunScoreStatus.CLOSED
            case BatchedSyncRunScoreStatus.ACTIVE:
                return next_ == BatchedSyncRunScoreStatus.SUSPENDED or next_ == BatchedSyncRunScoreStatus.CLOSED
            case BatchedSyncRunScoreStatus.SUSPENDED:
                return next_ == BatchedSyncRunScoreStatus.CLOSED
        return False

    def move_to(self, next_: BatchedSyncRunScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched sync run score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'batched sync run score'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.ends_at) + float(self.sequence), 2)

    def copy(self) -> BatchedSyncRunScore:
        return BatchedSyncRunScore(
            code=self.code,
            title=self.title,
            rate=self.rate,
            limit=self.limit,
            ends_at=self.ends_at,
            starts_at=self.starts_at,
            quantity=self.quantity,
            sequence=self.sequence,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_sync_run_score(code: str, title: str) -> BatchedSyncRunScore:
    """Starts a batched sync run score in status draft."""
    return BatchedSyncRunScore(
        code=code,
        title=title,
        rate=0.0,
        limit=0,
        ends_at=0,
        starts_at=0,
        quantity=0,
        sequence=0,
        tags=[],
        status=BatchedSyncRunScoreStatus.DRAFT,
    )


class BatchedSyncRunScoreRule(Protocol):
    """A rule a batched sync run score must pass. Check returns its problems, or none."""

    def check(self, item: BatchedSyncRunScore) -> list[str]: ...


@dataclass
class BatchedSyncRunScoreCodeLengthRule:
    max_length: int

    def check(self, item: BatchedSyncRunScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedSyncRunScoreCodePrefixRule:
    prefix: str

    def check(self, item: BatchedSyncRunScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedSyncRunScoreStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedSyncRunScore) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class BatchedSyncRunScoreRateRangeRule:
    min: float
    max: float

    def check(self, item: BatchedSyncRunScore) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedSyncRunScoreTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: BatchedSyncRunScore) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class BatchedSyncRunScoreTitleLengthRule:
    max_length: int

    def check(self, item: BatchedSyncRunScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedSyncRunScoreValidator:
    """Runs every rule of a batched sync run score."""

    rules: list[BatchedSyncRunScoreRule]

    def validate(self, item: BatchedSyncRunScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedSyncRunScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedSyncRunScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_sync_run_score_validator() -> BatchedSyncRunScoreValidator:
    return BatchedSyncRunScoreValidator(
        rules=[BatchedSyncRunScoreCodeLengthRule(max_length=16), BatchedSyncRunScoreCodePrefixRule(prefix="X"), BatchedSyncRunScoreStartsAtRangeRule(min=1000, max=3600), BatchedSyncRunScoreRateRangeRule(min=6.6, max=2305.8), BatchedSyncRunScoreTagsLimitRule(max_count=255, banned=[]), BatchedSyncRunScoreTitleLengthRule(max_length=16)],
    )


def normalize_batched_sync_run_score_code(code: str) -> str:
    """Puts a batched sync run score code in its canonical BSRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BSRS-"):
        return clean
    return f"BSRS-{clean.replace(' ', '-')}"


def batched_sync_run_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def batched_sync_run_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84994.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84994.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_batched_sync_run_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-sync-run-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_cursor_thresholds_for_score(items: list[PrimaryCursorThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_batched_sync_run_scores_from_threshold(items: list[PrimaryCursorThreshold]) -> list[BatchedSyncRunScore]:
    out: list[BatchedSyncRunScore] = []
    for item in items:
        derived = new_batched_sync_run_score(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_batched_sync_run_score(item: BatchedSyncRunScore) -> str:
    return classify_pending_cursor_estimate(item.effective_exposure())
