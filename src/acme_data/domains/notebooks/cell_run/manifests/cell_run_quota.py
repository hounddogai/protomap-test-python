"""Cell run quotas: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CellRunQuotaStatus(StrEnum):
    """Where a cell run quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CellRunQuota:
    """One cell run quota, with what the planners need to act on it."""

    code: str
    title: str
    summary: str
    retries: int
    accuracy: float
    feature_name: str
    ratio: float
    contact_email: str
    limit: int
    freshness_hours: int
    phone: str
    status: CellRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CellRunQuotaStatus) -> bool:
        match self.status:
            case CellRunQuotaStatus.OPEN:
                match next_:
                    case CellRunQuotaStatus.ARCHIVED:
                        return True
                return False
            case CellRunQuotaStatus.IN_REVIEW:
                match next_:
                    case CellRunQuotaStatus.REOPENED | CellRunQuotaStatus.ARCHIVED:
                        return True
                return False
            case CellRunQuotaStatus.RESOLVED:
                return next_ == CellRunQuotaStatus.REOPENED or next_ == CellRunQuotaStatus.ARCHIVED
            case CellRunQuotaStatus.REOPENED:
                return next_ == CellRunQuotaStatus.ARCHIVED
        return False

    def move_to(self, next_: CellRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(float(self.limit) * self.ratio, 2)

    def copy(self) -> CellRunQuota:
        return CellRunQuota(
            code=self.code,
            title=self.title,
            summary=self.summary,
            retries=self.retries,
            accuracy=self.accuracy,
            feature_name=self.feature_name,
            ratio=self.ratio,
            contact_email=self.contact_email,
            limit=self.limit,
            freshness_hours=self.freshness_hours,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cell_run_quota(code: str, title: str) -> CellRunQuota:
    """Starts a cell run quota in status open."""
    return CellRunQuota(
        code=code,
        title=title,
        summary="",
        retries=0,
        accuracy=0.0,
        feature_name="",
        ratio=0.0,
        contact_email="",
        limit=0,
        freshness_hours=0,
        phone="",
        status=CellRunQuotaStatus.OPEN,
    )


class CellRunQuotaRule(Protocol):
    """A rule a cell run quota must pass. Check returns its problems, or none."""

    def check(self, item: CellRunQuota) -> list[str]: ...


@dataclass
class CellRunQuotaRequiredCodeRule:
    message: str

    def check(self, item: CellRunQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunQuotaFeatureNameLengthRule:
    max_length: int

    def check(self, item: CellRunQuota) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunQuotaRequiredTitleRule:
    message: str

    def check(self, item: CellRunQuota) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunQuotaAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: CellRunQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is unknown"]
        return []


@dataclass
class CellRunQuotaRequiredSummaryRule:
    message: str

    def check(self, item: CellRunQuota) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunQuotaLimitRangeRule:
    min: int
    max: int

    def check(self, item: CellRunQuota) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class CellRunQuotaValidator:
    """Runs every rule of a cell run quota."""

    rules: list[CellRunQuotaRule]

    def validate(self, item: CellRunQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_quota_validator() -> CellRunQuotaValidator:
    return CellRunQuotaValidator(
        rules=[CellRunQuotaRequiredCodeRule(message="cell run quota needs this field"), CellRunQuotaFeatureNameLengthRule(max_length=3600), CellRunQuotaRequiredTitleRule(message="cell run quota needs an entry"), CellRunQuotaAllowedPhoneRule(allowed=["batched"]), CellRunQuotaRequiredSummaryRule(message="cell run quota needs this field"), CellRunQuotaLimitRangeRule(min=32, max=3600)],
    )


class CellRunQuotaStore(Protocol):
    """Keeps cell run quotas by code."""

    def find(self, code: str) -> CellRunQuota | None: ...

    def save(self, item: CellRunQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunQuota]: ...


@dataclass
class MemoryCellRunQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunQuota]
    order: list[str]

    def find(self, code: str) -> CellRunQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunQuota) -> None:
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

    def list(self) -> list[CellRunQuota]:
        out: list[CellRunQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_quota_store() -> CellRunQuotaStore:
    return MemoryCellRunQuotaStore(items={}, order=[])


@dataclass
class CachedCellRunQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunQuotaStore
    entries: dict[str, CellRunQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunQuota]:
        return self.inner.list()


def new_cached_cell_run_quota_store(inner: MemoryCellRunQuotaStore, ttl: int, clock: Clock) -> CellRunQuotaStore:
    return CachedCellRunQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunQuotaQuery:
    """Selects cell run quotas. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunQuota]) -> list[CellRunQuota]:
        matched: list[CellRunQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_quotas(store: CellRunQuotaStore, query: CellRunQuotaQuery) -> list[CellRunQuota]:
    return query.apply(store.list())


@dataclass
class CellRunQuotaView:
    """How screens and exports show a cell run quota."""

    code_text: str
    title_text: str
    summary: str
    retries_text: str
    accuracy: str
    feature_name: str
    ratio: str
    contact_email: str
    limit_text: str
    freshness_hours_text: str
    phone_text: str
    status_label: str


def to_cell_run_quota_view(item: CellRunQuota) -> CellRunQuotaView:
    return CellRunQuotaView(
        code_text=item.code,
        title_text=item.title,
        summary=truncate(item.summary, 80),
        retries_text=str(item.retries),
        accuracy=format(item.accuracy, ".2f"),
        feature_name=truncate(item.feature_name, 40),
        ratio=format(item.ratio, ".2f"),
        contact_email=item.contact_email,
        limit_text=str(item.limit),
        freshness_hours_text=str(item.freshness_hours),
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_quota_views(items: list[CellRunQuota]) -> list[CellRunQuotaView]:
    views: list[CellRunQuotaView] = []
    for item in items:
        views.append(to_cell_run_quota_view(item))
    return views


def sum_cell_run_quota_view(view: CellRunQuotaView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_accuracy = float(view.accuracy)
    parsed_ratio = float(view.ratio)
    return float(parsed_retries) + parsed_accuracy + parsed_ratio


@dataclass
class CellRunQuotaWorkflow:
    """Moves cell run quotas through their life cycle and keeps a journal of what it did."""

    store: CellRunQuotaStore
    validator: CellRunQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunQuotaStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunQuotaStatus.ARCHIVED)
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


def new_cell_run_quota_workflow(store: CellRunQuotaStore, clock: Clock) -> CellRunQuotaWorkflow:
    return CellRunQuotaWorkflow(store=store, validator=default_cell_run_quota_validator(), clock=clock, journal=[])


def probe_cell_run_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_cell_run_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_cell_run_quota(score: float) -> str:
    """Names the band a cell run quota score falls in."""
    if score < 26.0:
        return "minimal"
    if score < 28.7:
        return "high"
    if score < 67.3:
        return "watch"
    return "elevated"
