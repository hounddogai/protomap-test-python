"""Audit scores: the record, its validation rules, stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.mapping.masking_rule_mapping import MaskingRuleMapping
from acme_data.domains.governance.masking_rule.mapping.masking_rule_request import classify_masking_rule_request
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class AuditScoreStatus(StrEnum):
    """Where a audit score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AuditScore:
    """A audit score. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    owner_team: str
    reviewer: str
    status: AuditScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AuditScoreStatus) -> bool:
        match self.status:
            case AuditScoreStatus.IDLE:
                match next_:
                    case AuditScoreStatus.WARMING | AuditScoreStatus.STOPPED:
                        return True
                return False
            case AuditScoreStatus.WARMING:
                match next_:
                    case AuditScoreStatus.READY | AuditScoreStatus.STOPPED:
                        return True
                return False
            case AuditScoreStatus.READY:
                match next_:
                    case AuditScoreStatus.DRAINING:
                        return True
                return False
            case AuditScoreStatus.DRAINING:
                match next_:
                    case AuditScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'audit score'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> AuditScore:
        return AuditScore(
            code=self.code,
            label=self.label,
            score=self.score,
            owner_team=self.owner_team,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_audit_score(code: str, label: str) -> AuditScore:
    """Starts a audit score in status idle."""
    return AuditScore(code=code, label=label, score=0.0, owner_team="", reviewer="", status=AuditScoreStatus.IDLE)


class AuditScoreRule(Protocol):
    """A rule a audit score must pass. Check returns its problems, or none."""

    def check(self, item: AuditScore) -> list[str]: ...


@dataclass
class AuditScoreRequiredLabelRule:
    message: str

    def check(self, item: AuditScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditScoreReviewerLengthRule:
    max_length: int

    def check(self, item: AuditScore) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditScoreCodeLengthRule:
    max_length: int

    def check(self, item: AuditScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditScoreValidator:
    """Runs every rule of a audit score."""

    rules: list[AuditScoreRule]

    def validate(self, item: AuditScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_score_validator() -> AuditScoreValidator:
    return AuditScoreValidator(
        rules=[AuditScoreRequiredLabelRule(message="audit score needs a value"), AuditScoreReviewerLengthRule(max_length=16), AuditScoreCodeLengthRule(max_length=255)],
    )


class AuditScoreStore(Protocol):
    """Keeps audit scores by code."""

    def find(self, code: str) -> AuditScore | None: ...

    def save(self, item: AuditScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditScore]: ...


@dataclass
class MemoryAuditScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditScore]
    order: list[str]

    def find(self, code: str) -> AuditScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditScore) -> None:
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

    def list(self) -> list[AuditScore]:
        out: list[AuditScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_score_store() -> AuditScoreStore:
    return MemoryAuditScoreStore(items={}, order=[])


@dataclass
class CachedAuditScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditScoreStore
    entries: dict[str, AuditScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditScore]:
        return self.inner.list()


def new_cached_audit_score_store(inner: MemoryAuditScoreStore, ttl: int, clock: Clock) -> AuditScoreStore:
    return CachedAuditScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditScoreQuery:
    """Selects audit scores. Empty fields match all."""

    owner_team: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditScore) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditScore]) -> list[AuditScore]:
        matched: list[AuditScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_scores(store: AuditScoreStore, query: AuditScoreQuery) -> list[AuditScore]:
    return query.apply(store.list())


@dataclass
class AuditScoreView:
    """How screens and exports show a audit score."""

    code: str
    label: str
    score: str
    owner_team_text: str
    reviewer: str
    status_label: str


def to_audit_score_view(item: AuditScore) -> AuditScoreView:
    return AuditScoreView(
        code=item.code,
        label=truncate(item.label, 40),
        score=format(item.score, ".2f"),
        owner_team_text=item.owner_team,
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_audit_score_views(items: list[AuditScore]) -> list[AuditScoreView]:
    views: list[AuditScoreView] = []
    for item in items:
        views.append(to_audit_score_view(item))
    return views


def sum_audit_score_view(view: AuditScoreView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def audit_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_audit_score(score: float) -> str:
    """Names the band a audit score score falls in."""
    if score < 1.5:
        return "medium"
    if score < 15.0:
        return "watch"
    return "minimal"


def merge_audit_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_masking_rule_mappings_for_score(items: list[MaskingRuleMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_audit_scores_from_mapping(items: list[MaskingRuleMapping]) -> list[AuditScore]:
    out: list[AuditScore] = []
    for item in items:
        derived = new_audit_score(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_audit_score(item: AuditScore) -> str:
    return classify_masking_rule_request(item.measured_value())
