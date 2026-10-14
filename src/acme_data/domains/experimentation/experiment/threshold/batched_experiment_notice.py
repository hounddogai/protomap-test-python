"""Batched experiment notices: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedExperimentNoticeStatus(StrEnum):
    """Where a batched experiment notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedExperimentNotice:
    """A batched experiment notice as the experiment team keeps it."""

    code: str
    label: str
    sequence: int
    schema_version: int
    reviewer: str
    status: BatchedExperimentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExperimentNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedExperimentNoticeStatus) -> bool:
        match self.status:
            case BatchedExperimentNoticeStatus.OPEN:
                match next_:
                    case BatchedExperimentNoticeStatus.RESOLVED | BatchedExperimentNoticeStatus.ARCHIVED:
                        return True
                return False
            case BatchedExperimentNoticeStatus.IN_REVIEW:
                match next_:
                    case BatchedExperimentNoticeStatus.RESOLVED | BatchedExperimentNoticeStatus.REOPENED:
                        return True
                return False
            case BatchedExperimentNoticeStatus.RESOLVED:
                match next_:
                    case BatchedExperimentNoticeStatus.REOPENED | BatchedExperimentNoticeStatus.ARCHIVED:
                        return True
                return False
            case BatchedExperimentNoticeStatus.REOPENED:
                return next_ == BatchedExperimentNoticeStatus.ARCHIVED
        return False

    def move_to(self, next_: BatchedExperimentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched experiment notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.sequence) * float(self.schema_version), 2)

    def copy(self) -> BatchedExperimentNotice:
        return BatchedExperimentNotice(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            schema_version=self.schema_version,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_experiment_notice(code: str, label: str) -> BatchedExperimentNotice:
    """Starts a batched experiment notice in status open."""
    return BatchedExperimentNotice(
        code=code,
        label=label,
        sequence=0,
        schema_version=0,
        reviewer="",
        status=BatchedExperimentNoticeStatus.OPEN,
    )


class BatchedExperimentNoticeRule(Protocol):
    """A rule a batched experiment notice must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExperimentNotice) -> list[str]: ...


@dataclass
class BatchedExperimentNoticeRequiredCodeRule:
    message: str

    def check(self, item: BatchedExperimentNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExperimentNoticeSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedExperimentNotice) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class BatchedExperimentNoticeLabelLengthRule:
    max_length: int

    def check(self, item: BatchedExperimentNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExperimentNoticeCodeLengthRule:
    max_length: int

    def check(self, item: BatchedExperimentNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExperimentNoticeValidator:
    """Runs every rule of a batched experiment notice."""

    rules: list[BatchedExperimentNoticeRule]

    def validate(self, item: BatchedExperimentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedExperimentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExperimentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_experiment_notice_validator() -> BatchedExperimentNoticeValidator:
    return BatchedExperimentNoticeValidator(
        rules=[BatchedExperimentNoticeRequiredCodeRule(message="batched experiment notice needs this field"), BatchedExperimentNoticeSchemaVersionRangeRule(min=32, max=1000), BatchedExperimentNoticeLabelLengthRule(max_length=255), BatchedExperimentNoticeCodeLengthRule(max_length=32)],
    )


class BatchedExperimentNoticeStore(Protocol):
    """Keeps batched experiment notices by code."""

    def find(self, code: str) -> BatchedExperimentNotice | None: ...

    def save(self, item: BatchedExperimentNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExperimentNotice]: ...


@dataclass
class MemoryBatchedExperimentNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExperimentNotice]
    order: list[str]

    def find(self, code: str) -> BatchedExperimentNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExperimentNotice) -> None:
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

    def list(self) -> list[BatchedExperimentNotice]:
        out: list[BatchedExperimentNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_experiment_notice_store() -> BatchedExperimentNoticeStore:
    return MemoryBatchedExperimentNoticeStore(items={}, order=[])


@dataclass
class CachedBatchedExperimentNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExperimentNoticeStore
    entries: dict[str, BatchedExperimentNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExperimentNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExperimentNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExperimentNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExperimentNotice]:
        return self.inner.list()


def new_cached_batched_experiment_notice_store(
    inner: MemoryBatchedExperimentNoticeStore,
    ttl: int,
    clock: Clock,
) -> BatchedExperimentNoticeStore:
    return CachedBatchedExperimentNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExperimentNoticeQuery:
    """Selects batched experiment notices. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExperimentNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExperimentNotice]) -> list[BatchedExperimentNotice]:
        matched: list[BatchedExperimentNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_experiment_notices(
    store: BatchedExperimentNoticeStore,
    query: BatchedExperimentNoticeQuery,
) -> list[BatchedExperimentNotice]:
    return query.apply(store.list())


@dataclass
class BatchedExperimentNoticeView:
    """How screens and exports show a batched experiment notice."""

    code_text: str
    label_text: str
    sequence: str
    schema_version: str
    reviewer: str
    status_label: str


def to_batched_experiment_notice_view(item: BatchedExperimentNotice) -> BatchedExperimentNoticeView:
    return BatchedExperimentNoticeView(
        code_text=item.code,
        label_text=item.label,
        sequence=str(item.sequence),
        schema_version=str(item.schema_version),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_batched_experiment_notice_views(items: list[BatchedExperimentNotice]) -> list[BatchedExperimentNoticeView]:
    views: list[BatchedExperimentNoticeView] = []
    for item in items:
        views.append(to_batched_experiment_notice_view(item))
    return views


def sum_batched_experiment_notice_view(view: BatchedExperimentNoticeView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_sequence) + float(parsed_schema_version)


@dataclass
class BatchedExperimentNoticeService:
    """Moves batched experiment notices through their life cycle and keeps a journal of what it did."""

    store: BatchedExperimentNoticeStore
    validator: BatchedExperimentNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched experiment notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedExperimentNoticeStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched experiment notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedExperimentNoticeStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_batched_experiment_notice_service(
    store: BatchedExperimentNoticeStore,
    clock: Clock,
) -> BatchedExperimentNoticeService:
    return BatchedExperimentNoticeService(
        store=store,
        validator=default_batched_experiment_notice_validator(),
        clock=clock,
        journal=[],
    )


def probe_batched_experiment_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-experiment-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_experiment_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_batched_experiment_notice(score: float) -> str:
    """Names the band a batched experiment notice score falls in."""
    if score < 18.1:
        return "critical"
    if score < 43.0:
        return "watch"
    if score < 62.2:
        return "medium"
    return "ok"


def normalize_batched_experiment_notice_code(code: str) -> str:
    """Puts a batched experiment notice code in its canonical BEN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BEN-"):
        return clean
    return f"BEN-{clean.replace(' ', '-')}"
