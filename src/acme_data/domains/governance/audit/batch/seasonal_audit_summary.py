"""Seasonal audit summaries: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalAuditSummaryStatus(StrEnum):
    """Where a seasonal audit summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalAuditSummary:
    """A seasonal audit summary as the audit team keeps it."""

    code: str
    label: str
    title: str
    visible: bool
    score: float
    currency: str
    region: str
    schema_version: int
    status: SeasonalAuditSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAuditSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalAuditSummaryStatus) -> bool:
        match self.status:
            case SeasonalAuditSummaryStatus.OPEN:
                return next_ == SeasonalAuditSummaryStatus.IN_REVIEW or next_ == SeasonalAuditSummaryStatus.ARCHIVED
            case SeasonalAuditSummaryStatus.IN_REVIEW:
                match next_:
                    case SeasonalAuditSummaryStatus.RESOLVED | SeasonalAuditSummaryStatus.REOPENED:
                        return True
                return False
            case SeasonalAuditSummaryStatus.RESOLVED:
                match next_:
                    case SeasonalAuditSummaryStatus.REOPENED:
                        return True
                return False
            case SeasonalAuditSummaryStatus.REOPENED:
                return next_ == SeasonalAuditSummaryStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalAuditSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal audit summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'seasonal audit summary'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.schema_version) - self.score, 2)

    def copy(self) -> SeasonalAuditSummary:
        return SeasonalAuditSummary(
            code=self.code,
            label=self.label,
            title=self.title,
            visible=self.visible,
            score=self.score,
            currency=self.currency,
            region=self.region,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_audit_summary(code: str, label: str) -> SeasonalAuditSummary:
    """Starts a seasonal audit summary in status open."""
    return SeasonalAuditSummary(
        code=code,
        label=label,
        title="",
        visible=False,
        score=0.0,
        currency="",
        region="",
        schema_version=0,
        status=SeasonalAuditSummaryStatus.OPEN,
    )


class SeasonalAuditSummaryRule(Protocol):
    """A rule a seasonal audit summary must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalAuditSummary) -> list[str]: ...


@dataclass
class SeasonalAuditSummaryLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditSummaryCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditSummaryCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalAuditSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalAuditSummaryCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditSummary) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditSummarySchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalAuditSummary) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalAuditSummaryTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditSummaryValidator:
    """Runs every rule of a seasonal audit summary."""

    rules: list[SeasonalAuditSummaryRule]

    def validate(self, item: SeasonalAuditSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalAuditSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalAuditSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_audit_summary_validator() -> SeasonalAuditSummaryValidator:
    return SeasonalAuditSummaryValidator(
        rules=[SeasonalAuditSummaryLabelLengthRule(max_length=86400), SeasonalAuditSummaryCodeLengthRule(max_length=120), SeasonalAuditSummaryCodePrefixRule(prefix="REF"), SeasonalAuditSummaryCurrencyLengthRule(max_length=3600), SeasonalAuditSummarySchemaVersionRangeRule(min=32, max=3600), SeasonalAuditSummaryTitleLengthRule(max_length=120)],
    )


class SeasonalAuditSummaryStore(Protocol):
    """Keeps seasonal audit summaries by code."""

    def find(self, code: str) -> SeasonalAuditSummary | None: ...

    def save(self, item: SeasonalAuditSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalAuditSummary]: ...


@dataclass
class MemorySeasonalAuditSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalAuditSummary]
    order: list[str]

    def find(self, code: str) -> SeasonalAuditSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalAuditSummary) -> None:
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

    def list(self) -> list[SeasonalAuditSummary]:
        out: list[SeasonalAuditSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_audit_summary_store() -> SeasonalAuditSummaryStore:
    return MemorySeasonalAuditSummaryStore(items={}, order=[])


@dataclass
class CachedSeasonalAuditSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalAuditSummaryStore
    entries: dict[str, SeasonalAuditSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalAuditSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalAuditSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalAuditSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalAuditSummary]:
        return self.inner.list()


def new_cached_seasonal_audit_summary_store(
    inner: MemorySeasonalAuditSummaryStore,
    ttl: int,
    clock: Clock,
) -> SeasonalAuditSummaryStore:
    return CachedSeasonalAuditSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalAuditSummaryQuery:
    """Selects seasonal audit summaries. Empty fields match all."""

    region: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalAuditSummary) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalAuditSummary]) -> list[SeasonalAuditSummary]:
        matched: list[SeasonalAuditSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_audit_summaries(
    store: SeasonalAuditSummaryStore,
    query: SeasonalAuditSummaryQuery,
) -> list[SeasonalAuditSummary]:
    return query.apply(store.list())


@dataclass
class SeasonalAuditSummaryView:
    """How screens and exports show a seasonal audit summary."""

    code_text: str
    label: str
    title: str
    visible: str
    score: str
    currency: str
    region_text: str
    schema_version: str
    status_label: str


def to_seasonal_audit_summary_view(item: SeasonalAuditSummary) -> SeasonalAuditSummaryView:
    return SeasonalAuditSummaryView(
        code_text=item.code,
        label=item.label,
        title=item.title,
        visible=f"{item.visible}",
        score=format(item.score, ".2f"),
        currency=item.currency,
        region_text=item.region,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_audit_summary_views(items: list[SeasonalAuditSummary]) -> list[SeasonalAuditSummaryView]:
    views: list[SeasonalAuditSummaryView] = []
    for item in items:
        views.append(to_seasonal_audit_summary_view(item))
    return views


def sum_seasonal_audit_summary_view(view: SeasonalAuditSummaryView) -> float:
    parsed_score = float(view.score)
    parsed_schema_version = int(view.schema_version)
    return parsed_score + float(parsed_schema_version)


@dataclass
class SeasonalAuditSummaryService:
    """Moves seasonal audit summaries through their life cycle and keeps a journal of what it did."""

    store: SeasonalAuditSummaryStore
    validator: SeasonalAuditSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal audit summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalAuditSummaryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal audit summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalAuditSummaryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_seasonal_audit_summary_service(
    store: SeasonalAuditSummaryStore,
    clock: Clock,
) -> SeasonalAuditSummaryService:
    return SeasonalAuditSummaryService(
        store=store,
        validator=default_seasonal_audit_summary_validator(),
        clock=clock,
        journal=[],
    )


def probe_seasonal_audit_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-audit-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_audit_summary_code(code: str) -> str:
    """Puts a seasonal audit summary code in its canonical SAS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SAS-"):
        return clean
    return f"SAS-{clean.replace(' ', '-')}"


def classify_seasonal_audit_summary(score: float) -> str:
    """Names the band a seasonal audit summary score falls in."""
    if score < 3.7:
        return "minimal"
    if score < 21.8:
        return "ok"
    if score < 87.8:
        return "critical"
    return "watch"


def seasonal_audit_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87355.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87355.0:
            break
        spent += amount
        accepted += 1
    return accepted
