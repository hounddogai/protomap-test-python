"""Evaluation notices: the record, its validation rules, stores, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.adjustment.rollback_cycle import normalize_rollback_cycle_code
from acme_data.domains.mlops.rollback.adjustment.rollback_request import RollbackRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationNoticeStatus(StrEnum):
    """Where a evaluation notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationNotice:
    """A evaluation notice as the evaluation team keeps it."""

    code: str
    name: str
    attributes: dict[str, str]
    row_count: int
    updated_at: int
    tags: list[str]
    region: str
    limit: int
    dataset_id: str
    phone: str
    status: EvaluationNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationNoticeStatus) -> bool:
        match self.status:
            case EvaluationNoticeStatus.NEW:
                return next_ == EvaluationNoticeStatus.RUNNING or next_ == EvaluationNoticeStatus.DONE
            case EvaluationNoticeStatus.QUEUED:
                match next_:
                    case EvaluationNoticeStatus.RUNNING | EvaluationNoticeStatus.FAILED:
                        return True
                return False
            case EvaluationNoticeStatus.RUNNING:
                match next_:
                    case EvaluationNoticeStatus.DONE | EvaluationNoticeStatus.FAILED:
                        return True
                return False
            case EvaluationNoticeStatus.DONE:
                match next_:
                    case EvaluationNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(float(self.updated_at) * float(self.row_count), 2)

    def copy(self) -> EvaluationNotice:
        return EvaluationNotice(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            row_count=self.row_count,
            updated_at=self.updated_at,
            tags=self.tags,
            region=self.region,
            limit=self.limit,
            dataset_id=self.dataset_id,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_evaluation_notice(code: str, name: str) -> EvaluationNotice:
    """Starts a evaluation notice in status new."""
    return EvaluationNotice(
        code=code,
        name=name,
        attributes={},
        row_count=0,
        updated_at=0,
        tags=[],
        region="",
        limit=0,
        dataset_id="",
        phone="",
        status=EvaluationNoticeStatus.NEW,
    )


class EvaluationNoticeRule(Protocol):
    """A rule a evaluation notice must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationNotice) -> list[str]: ...


@dataclass
class EvaluationNoticeRequiredDatasetIdRule:
    message: str

    def check(self, item: EvaluationNotice) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationNoticeCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationNoticeNameLengthRule:
    max_length: int

    def check(self, item: EvaluationNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationNoticeLimitRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationNotice) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class EvaluationNoticeValidator:
    """Runs every rule of a evaluation notice."""

    rules: list[EvaluationNoticeRule]

    def validate(self, item: EvaluationNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_notice_validator() -> EvaluationNoticeValidator:
    return EvaluationNoticeValidator(
        rules=[EvaluationNoticeRequiredDatasetIdRule(message="evaluation notice needs an entry"), EvaluationNoticeCodePrefixRule(prefix="ACM"), EvaluationNoticeNameLengthRule(max_length=32), EvaluationNoticeLimitRangeRule(min=80, max=86400)],
    )


class EvaluationNoticeStore(Protocol):
    """Keeps evaluation notices by code."""

    def find(self, code: str) -> EvaluationNotice | None: ...

    def save(self, item: EvaluationNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationNotice]: ...


@dataclass
class MemoryEvaluationNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationNotice]
    order: list[str]

    def find(self, code: str) -> EvaluationNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationNotice) -> None:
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

    def list(self) -> list[EvaluationNotice]:
        out: list[EvaluationNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_notice_store() -> EvaluationNoticeStore:
    return MemoryEvaluationNoticeStore(items={}, order=[])


@dataclass
class CachedEvaluationNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationNoticeStore
    entries: dict[str, EvaluationNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationNotice]:
        return self.inner.list()


def new_cached_evaluation_notice_store(
    inner: MemoryEvaluationNoticeStore,
    ttl: int,
    clock: Clock,
) -> EvaluationNoticeStore:
    return CachedEvaluationNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationNoticeQuery:
    """Selects evaluation notices. Empty fields match all."""

    region: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationNotice) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationNotice]) -> list[EvaluationNotice]:
        matched: list[EvaluationNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_notices(store: EvaluationNoticeStore, query: EvaluationNoticeQuery) -> list[EvaluationNotice]:
    return query.apply(store.list())


@dataclass
class EvaluationNoticeReport:
    """Totals of evaluation notices by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_evaluation_notice_report(
    title: str,
    items: list[EvaluationNotice],
    clock: Clock,
) -> EvaluationNoticeReport:
    groups: dict[str, list[EvaluationNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[EvaluationNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return EvaluationNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def evaluation_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52334.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52334.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_evaluation_notice(score: float) -> str:
    """Names the band a evaluation notice score falls in."""
    if score < 23.8:
        return "ok"
    if score < 28.7:
        return "low"
    if score < 39.5:
        return "minimal"
    if score < 96.6:
        return "medium"
    return "high"


def summarize_rollback_requests_for_notice(items: list[RollbackRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_evaluation_notices_from_request(items: list[RollbackRequest]) -> list[EvaluationNotice]:
    out: list[EvaluationNotice] = []
    for item in items:
        derived = new_evaluation_notice(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_evaluation_notice_extra(item: EvaluationNotice) -> str:
    return normalize_rollback_cycle_code(item.code)
