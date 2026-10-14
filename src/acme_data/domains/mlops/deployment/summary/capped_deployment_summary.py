"""Capped deployment summaries: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedDeploymentSummaryStatus(StrEnum):
    """Where a capped deployment summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedDeploymentSummary:
    """One capped deployment summary, with what the planners need to act on it."""

    code: str
    name: str
    margin: float
    window_days: int
    partition: str
    attributes: dict[str, str]
    status: CappedDeploymentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDeploymentSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedDeploymentSummaryStatus) -> bool:
        match self.status:
            case CappedDeploymentSummaryStatus.NEW:
                match next_:
                    case CappedDeploymentSummaryStatus.FAILED:
                        return True
                return False
            case CappedDeploymentSummaryStatus.QUEUED:
                return next_ == CappedDeploymentSummaryStatus.FAILED
            case CappedDeploymentSummaryStatus.RUNNING:
                return next_ == CappedDeploymentSummaryStatus.FAILED
            case CappedDeploymentSummaryStatus.DONE:
                match next_:
                    case CappedDeploymentSummaryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedDeploymentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped deployment summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped deployment summary'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.window_days) + self.margin, 2)

    def copy(self) -> CappedDeploymentSummary:
        return CappedDeploymentSummary(
            code=self.code,
            name=self.name,
            margin=self.margin,
            window_days=self.window_days,
            partition=self.partition,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_deployment_summary(code: str, name: str) -> CappedDeploymentSummary:
    """Starts a capped deployment summary in status new."""
    return CappedDeploymentSummary(
        code=code,
        name=name,
        margin=0.0,
        window_days=0,
        partition="",
        attributes={},
        status=CappedDeploymentSummaryStatus.NEW,
    )


class CappedDeploymentSummaryRule(Protocol):
    """A rule a capped deployment summary must pass. Check returns its problems, or none."""

    def check(self, item: CappedDeploymentSummary) -> list[str]: ...


@dataclass
class CappedDeploymentSummaryCodePrefixRule:
    prefix: str

    def check(self, item: CappedDeploymentSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedDeploymentSummaryWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: CappedDeploymentSummary) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedDeploymentSummaryRequiredCodeRule:
    message: str

    def check(self, item: CappedDeploymentSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeploymentSummaryPartitionLengthRule:
    max_length: int

    def check(self, item: CappedDeploymentSummary) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDeploymentSummaryMarginRangeRule:
    min: float
    max: float

    def check(self, item: CappedDeploymentSummary) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class CappedDeploymentSummaryRequiredNameRule:
    message: str

    def check(self, item: CappedDeploymentSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeploymentSummaryValidator:
    """Runs every rule of a capped deployment summary."""

    rules: list[CappedDeploymentSummaryRule]

    def validate(self, item: CappedDeploymentSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedDeploymentSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDeploymentSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_deployment_summary_validator() -> CappedDeploymentSummaryValidator:
    return CappedDeploymentSummaryValidator(
        rules=[CappedDeploymentSummaryCodePrefixRule(prefix="Q"), CappedDeploymentSummaryWindowDaysRangeRule(min=64, max=120), CappedDeploymentSummaryRequiredCodeRule(message="capped deployment summary needs an entry"), CappedDeploymentSummaryPartitionLengthRule(max_length=120), CappedDeploymentSummaryMarginRangeRule(min=3.8, max=4185.7), CappedDeploymentSummaryRequiredNameRule(message="capped deployment summary needs a value")],
    )


class CappedDeploymentSummaryStore(Protocol):
    """Keeps capped deployment summaries by code."""

    def find(self, code: str) -> CappedDeploymentSummary | None: ...

    def save(self, item: CappedDeploymentSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDeploymentSummary]: ...


@dataclass
class MemoryCappedDeploymentSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDeploymentSummary]
    order: list[str]

    def find(self, code: str) -> CappedDeploymentSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDeploymentSummary) -> None:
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

    def list(self) -> list[CappedDeploymentSummary]:
        out: list[CappedDeploymentSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_deployment_summary_store() -> CappedDeploymentSummaryStore:
    return MemoryCappedDeploymentSummaryStore(items={}, order=[])


@dataclass
class CachedCappedDeploymentSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDeploymentSummaryStore
    entries: dict[str, CappedDeploymentSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDeploymentSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDeploymentSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDeploymentSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDeploymentSummary]:
        return self.inner.list()


def new_cached_capped_deployment_summary_store(
    inner: MemoryCappedDeploymentSummaryStore,
    ttl: int,
    clock: Clock,
) -> CappedDeploymentSummaryStore:
    return CachedCappedDeploymentSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedDeploymentSummaryQuery:
    """Selects capped deployment summaries. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDeploymentSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDeploymentSummary]) -> list[CappedDeploymentSummary]:
        matched: list[CappedDeploymentSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_deployment_summaries(
    store: CappedDeploymentSummaryStore,
    query: CappedDeploymentSummaryQuery,
) -> list[CappedDeploymentSummary]:
    return query.apply(store.list())


@dataclass
class CappedDeploymentSummaryView:
    """How screens and exports show a capped deployment summary."""

    code: str
    name: str
    margin: str
    window_days: str
    partition: str
    status_label: str


def to_capped_deployment_summary_view(item: CappedDeploymentSummary) -> CappedDeploymentSummaryView:
    return CappedDeploymentSummaryView(
        code=item.code,
        name=truncate(item.name, 120),
        margin=format(item.margin, ".2f"),
        window_days=str(item.window_days),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_capped_deployment_summary_views(items: list[CappedDeploymentSummary]) -> list[CappedDeploymentSummaryView]:
    views: list[CappedDeploymentSummaryView] = []
    for item in items:
        views.append(to_capped_deployment_summary_view(item))
    return views


def sum_capped_deployment_summary_view(view: CappedDeploymentSummaryView) -> float:
    parsed_margin = float(view.margin)
    parsed_window_days = int(view.window_days)
    return parsed_margin + float(parsed_window_days)


@dataclass
class CappedDeploymentSummaryCoordinator:
    """Moves capped deployment summaries through their life cycle and keeps a journal of what it did."""

    store: CappedDeploymentSummaryStore
    validator: CappedDeploymentSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped deployment summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedDeploymentSummaryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped deployment summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedDeploymentSummaryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_capped_deployment_summary_coordinator(
    store: CappedDeploymentSummaryStore,
    clock: Clock,
) -> CappedDeploymentSummaryCoordinator:
    return CappedDeploymentSummaryCoordinator(
        store=store,
        validator=default_capped_deployment_summary_validator(),
        clock=clock,
        journal=[],
    )


def classify_capped_deployment_summary(score: float) -> str:
    """Names the band a capped deployment summary score falls in."""
    if score < 29.4:
        return "critical"
    if score < 74.3:
        return "high"
    return "minimal"


def merge_capped_deployment_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_capped_deployment_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-deployment-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_capped_deployment_summary_code(code: str) -> str:
    """Puts a capped deployment summary code in its canonical CDS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CDS-"):
        return clean
    return f"CDS-{clean.replace(' ', '-')}"
