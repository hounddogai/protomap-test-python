"""Primary topic mappings: the record, its validation rules, stores, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.threshold.primary_replay_proposal import PrimaryReplayProposal
from acme_data.domains.streaming.replay.threshold.replay_snapshot import replay_snapshot_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryTopicMappingStatus(StrEnum):
    """Where a primary topic mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryTopicMapping:
    """A primary topic mapping as the topic team keeps it."""

    code: str
    label: str
    approved: bool
    currency: str
    locale: str
    contact_email: str
    job_id: str
    region: str
    score: float
    status: PrimaryTopicMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryTopicMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryTopicMappingStatus) -> bool:
        match self.status:
            case PrimaryTopicMappingStatus.NEW:
                match next_:
                    case PrimaryTopicMappingStatus.QUEUED | PrimaryTopicMappingStatus.DONE:
                        return True
                return False
            case PrimaryTopicMappingStatus.QUEUED:
                return next_ == PrimaryTopicMappingStatus.DONE or next_ == PrimaryTopicMappingStatus.FAILED
            case PrimaryTopicMappingStatus.RUNNING:
                return next_ == PrimaryTopicMappingStatus.DONE or next_ == PrimaryTopicMappingStatus.FAILED
            case PrimaryTopicMappingStatus.DONE:
                match next_:
                    case PrimaryTopicMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryTopicMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary topic mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary topic mapping'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PrimaryTopicMapping:
        return PrimaryTopicMapping(
            code=self.code,
            label=self.label,
            approved=self.approved,
            currency=self.currency,
            locale=self.locale,
            contact_email=self.contact_email,
            job_id=self.job_id,
            region=self.region,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_topic_mapping(code: str, label: str) -> PrimaryTopicMapping:
    """Starts a primary topic mapping in status new."""
    return PrimaryTopicMapping(
        code=code,
        label=label,
        approved=False,
        currency="",
        locale="",
        contact_email="",
        job_id="",
        region="",
        score=0.0,
        status=PrimaryTopicMappingStatus.NEW,
    )


class PrimaryTopicMappingRule(Protocol):
    """A rule a primary topic mapping must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryTopicMapping) -> list[str]: ...


@dataclass
class PrimaryTopicMappingCurrencyLengthRule:
    max_length: int

    def check(self, item: PrimaryTopicMapping) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTopicMappingRequiredLabelRule:
    message: str

    def check(self, item: PrimaryTopicMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTopicMappingApprovedGuardRule:
    limit: float

    def check(self, item: PrimaryTopicMapping) -> list[str]:
        if item.approved and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryTopicMappingScoreRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryTopicMapping) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class PrimaryTopicMappingCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryTopicMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTopicMappingAllowedRegionRule:
    allowed: list[str]

    def check(self, item: PrimaryTopicMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is out of range"]
        return []


@dataclass
class PrimaryTopicMappingValidator:
    """Runs every rule of a primary topic mapping."""

    rules: list[PrimaryTopicMappingRule]

    def validate(self, item: PrimaryTopicMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryTopicMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryTopicMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_topic_mapping_validator() -> PrimaryTopicMappingValidator:
    return PrimaryTopicMappingValidator(
        rules=[PrimaryTopicMappingCurrencyLengthRule(max_length=64), PrimaryTopicMappingRequiredLabelRule(message="primary topic mapping needs a value"), PrimaryTopicMappingApprovedGuardRule(limit=6.9), PrimaryTopicMappingScoreRangeRule(min=0.0, max=1465.3), PrimaryTopicMappingCodeLengthRule(max_length=1000), PrimaryTopicMappingAllowedRegionRule(allowed=[])],
    )


class PrimaryTopicMappingStore(Protocol):
    """Keeps primary topic mappings by code."""

    def find(self, code: str) -> PrimaryTopicMapping | None: ...

    def save(self, item: PrimaryTopicMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryTopicMapping]: ...


@dataclass
class MemoryPrimaryTopicMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryTopicMapping]
    order: list[str]

    def find(self, code: str) -> PrimaryTopicMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryTopicMapping) -> None:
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

    def list(self) -> list[PrimaryTopicMapping]:
        out: list[PrimaryTopicMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_topic_mapping_store() -> PrimaryTopicMappingStore:
    return MemoryPrimaryTopicMappingStore(items={}, order=[])


@dataclass
class CachedPrimaryTopicMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryTopicMappingStore
    entries: dict[str, PrimaryTopicMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryTopicMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryTopicMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryTopicMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryTopicMapping]:
        return self.inner.list()


def new_cached_primary_topic_mapping_store(
    inner: MemoryPrimaryTopicMappingStore,
    ttl: int,
    clock: Clock,
) -> PrimaryTopicMappingStore:
    return CachedPrimaryTopicMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryTopicMappingQuery:
    """Selects primary topic mappings. Empty fields match all."""

    locale: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryTopicMapping) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryTopicMapping]) -> list[PrimaryTopicMapping]:
        matched: list[PrimaryTopicMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_topic_mappings(
    store: PrimaryTopicMappingStore,
    query: PrimaryTopicMappingQuery,
) -> list[PrimaryTopicMapping]:
    return query.apply(store.list())


@dataclass
class PrimaryTopicMappingReport:
    """Totals of primary topic mappings by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_primary_topic_mapping_report(
    title: str,
    items: list[PrimaryTopicMapping],
    clock: Clock,
) -> PrimaryTopicMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryTopicMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_topic_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_primary_topic_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-topic-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_replay_proposals_for_mapping(items: list[PrimaryReplayProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_primary_topic_mappings_from_proposal(items: list[PrimaryReplayProposal]) -> list[PrimaryTopicMapping]:
    out: list[PrimaryTopicMapping] = []
    for item in items:
        derived = new_primary_topic_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_primary_topic_mapping(item: PrimaryTopicMapping) -> str:
    return replay_snapshot_bucket(item.measured_value())
