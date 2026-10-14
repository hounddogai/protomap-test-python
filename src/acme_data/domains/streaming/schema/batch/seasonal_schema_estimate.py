"""Seasonal schema estimates: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class SeasonalSchemaEstimateStatus(StrEnum):
    """Where a seasonal schema estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalSchemaEstimate:
    """One seasonal schema estimate, with what the planners need to act on it."""

    code: str
    title: str
    job_id: str
    threshold: float
    owner_id: str
    schema_version: int
    weight: float
    status: SeasonalSchemaEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSchemaEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalSchemaEstimateStatus) -> bool:
        match self.status:
            case SeasonalSchemaEstimateStatus.PROPOSED:
                return next_ == SeasonalSchemaEstimateStatus.REJECTED
            case SeasonalSchemaEstimateStatus.APPROVED:
                return next_ == SeasonalSchemaEstimateStatus.REJECTED or next_ == SeasonalSchemaEstimateStatus.WITHDRAWN
            case SeasonalSchemaEstimateStatus.REJECTED:
                return next_ == SeasonalSchemaEstimateStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalSchemaEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal schema estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_total(self) -> float:
        return round(self.threshold + self.weight, 2)

    def copy(self) -> SeasonalSchemaEstimate:
        return SeasonalSchemaEstimate(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            threshold=self.threshold,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_schema_estimate(code: str, title: str) -> SeasonalSchemaEstimate:
    """Starts a seasonal schema estimate in status proposed."""
    return SeasonalSchemaEstimate(
        code=code,
        title=title,
        job_id="",
        threshold=0.0,
        owner_id="",
        schema_version=0,
        weight=0.0,
        status=SeasonalSchemaEstimateStatus.PROPOSED,
    )


class SeasonalSchemaEstimateRule(Protocol):
    """A rule a seasonal schema estimate must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSchemaEstimate) -> list[str]: ...


@dataclass
class SeasonalSchemaEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalSchemaEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class SeasonalSchemaEstimateCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalSchemaEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalSchemaEstimateRequiredCodeRule:
    message: str

    def check(self, item: SeasonalSchemaEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSchemaEstimateValidator:
    """Runs every rule of a seasonal schema estimate."""

    rules: list[SeasonalSchemaEstimateRule]

    def validate(self, item: SeasonalSchemaEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalSchemaEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSchemaEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_schema_estimate_validator() -> SeasonalSchemaEstimateValidator:
    return SeasonalSchemaEstimateValidator(
        rules=[SeasonalSchemaEstimateAllowedCodeRule(allowed=["lenient", "regional", "tiered"]), SeasonalSchemaEstimateCodePrefixRule(prefix="REF"), SeasonalSchemaEstimateRequiredCodeRule(message="seasonal schema estimate needs an entry")],
    )


class SeasonalSchemaEstimateStore(Protocol):
    """Keeps seasonal schema estimates by code."""

    def find(self, code: str) -> SeasonalSchemaEstimate | None: ...

    def save(self, item: SeasonalSchemaEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSchemaEstimate]: ...


@dataclass
class MemorySeasonalSchemaEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSchemaEstimate]
    order: list[str]

    def find(self, code: str) -> SeasonalSchemaEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSchemaEstimate) -> None:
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

    def list(self) -> list[SeasonalSchemaEstimate]:
        out: list[SeasonalSchemaEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_schema_estimate_store() -> SeasonalSchemaEstimateStore:
    return MemorySeasonalSchemaEstimateStore(items={}, order=[])


@dataclass
class CachedSeasonalSchemaEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSchemaEstimateStore
    entries: dict[str, SeasonalSchemaEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSchemaEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSchemaEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSchemaEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSchemaEstimate]:
        return self.inner.list()


def new_cached_seasonal_schema_estimate_store(
    inner: MemorySeasonalSchemaEstimateStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSchemaEstimateStore:
    return CachedSeasonalSchemaEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSchemaEstimateQuery:
    """Selects seasonal schema estimates. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSchemaEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSchemaEstimate]) -> list[SeasonalSchemaEstimate]:
        matched: list[SeasonalSchemaEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_schema_estimates(
    store: SeasonalSchemaEstimateStore,
    query: SeasonalSchemaEstimateQuery,
) -> list[SeasonalSchemaEstimate]:
    return query.apply(store.list())


@dataclass
class SeasonalSchemaEstimateView:
    """How screens and exports show a seasonal schema estimate."""

    code_text: str
    title_text: str
    job_id: str
    threshold: str
    owner_id: str
    schema_version: str
    weight: str
    status_label: str


def to_seasonal_schema_estimate_view(item: SeasonalSchemaEstimate) -> SeasonalSchemaEstimateView:
    return SeasonalSchemaEstimateView(
        code_text=truncate(item.code, 40),
        title_text=item.title,
        job_id=truncate(item.job_id, 64),
        threshold=format(item.threshold, ".2f"),
        owner_id=truncate(item.owner_id, 120),
        schema_version=str(item.schema_version),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_schema_estimate_views(items: list[SeasonalSchemaEstimate]) -> list[SeasonalSchemaEstimateView]:
    views: list[SeasonalSchemaEstimateView] = []
    for item in items:
        views.append(to_seasonal_schema_estimate_view(item))
    return views


def sum_seasonal_schema_estimate_view(view: SeasonalSchemaEstimateView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_schema_version = int(view.schema_version)
    parsed_weight = float(view.weight)
    return parsed_threshold + float(parsed_schema_version) + parsed_weight


@dataclass
class SeasonalSchemaEstimateCoordinator:
    """Moves seasonal schema estimates through their life cycle and keeps a journal of what it did."""

    store: SeasonalSchemaEstimateStore
    validator: SeasonalSchemaEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal schema estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalSchemaEstimateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal schema estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalSchemaEstimateStatus.WITHDRAWN)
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


def new_seasonal_schema_estimate_coordinator(
    store: SeasonalSchemaEstimateStore,
    clock: Clock,
) -> SeasonalSchemaEstimateCoordinator:
    return SeasonalSchemaEstimateCoordinator(
        store=store,
        validator=default_seasonal_schema_estimate_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_schema_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78522.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78522.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_seasonal_schema_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_schema_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
