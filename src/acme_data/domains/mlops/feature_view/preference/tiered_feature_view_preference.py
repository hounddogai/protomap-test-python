"""Tiered feature view preferences: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class TieredFeatureViewPreferenceStatus(StrEnum):
    """Where a tiered feature view preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredFeatureViewPreference:
    """The record of a tiered feature view preference and its current status."""

    code: str
    title: str
    source: str
    summary: str
    job_id: str
    tags: list[str]
    ratio: float
    budget: float
    pinned: bool
    archived: bool
    grace_days: int
    status: TieredFeatureViewPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredFeatureViewPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredFeatureViewPreferenceStatus) -> bool:
        match self.status:
            case TieredFeatureViewPreferenceStatus.CREATED:
                return next_ == TieredFeatureViewPreferenceStatus.PUBLISHED
            case TieredFeatureViewPreferenceStatus.VALIDATED:
                return next_ == TieredFeatureViewPreferenceStatus.RETIRED
            case TieredFeatureViewPreferenceStatus.PUBLISHED:
                match next_:
                    case TieredFeatureViewPreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredFeatureViewPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered feature view preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(self.ratio * self.budget, 2)

    def copy(self) -> TieredFeatureViewPreference:
        return TieredFeatureViewPreference(
            code=self.code,
            title=self.title,
            source=self.source,
            summary=self.summary,
            job_id=self.job_id,
            tags=self.tags,
            ratio=self.ratio,
            budget=self.budget,
            pinned=self.pinned,
            archived=self.archived,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_feature_view_preference(code: str, title: str) -> TieredFeatureViewPreference:
    """Starts a tiered feature view preference in status created."""
    return TieredFeatureViewPreference(
        code=code,
        title=title,
        source="",
        summary="",
        job_id="",
        tags=[],
        ratio=0.0,
        budget=0.0,
        pinned=False,
        archived=False,
        grace_days=0,
        status=TieredFeatureViewPreferenceStatus.CREATED,
    )


class TieredFeatureViewPreferenceRule(Protocol):
    """A rule a tiered feature view preference must pass. Check returns its problems, or none."""

    def check(self, item: TieredFeatureViewPreference) -> list[str]: ...


@dataclass
class TieredFeatureViewPreferencePinnedGuardRule:
    limit: float

    def check(self, item: TieredFeatureViewPreference) -> list[str]:
        if item.pinned and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while pinned"]
        return []


@dataclass
class TieredFeatureViewPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: TieredFeatureViewPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredFeatureViewPreferenceSourceLengthRule:
    max_length: int

    def check(self, item: TieredFeatureViewPreference) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredFeatureViewPreferenceTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TieredFeatureViewPreference) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TieredFeatureViewPreferenceGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: TieredFeatureViewPreference) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredFeatureViewPreferenceValidator:
    """Runs every rule of a tiered feature view preference."""

    rules: list[TieredFeatureViewPreferenceRule]

    def validate(self, item: TieredFeatureViewPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredFeatureViewPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredFeatureViewPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_feature_view_preference_validator() -> TieredFeatureViewPreferenceValidator:
    return TieredFeatureViewPreferenceValidator(
        rules=[TieredFeatureViewPreferencePinnedGuardRule(limit=0.7), TieredFeatureViewPreferenceTitleLengthRule(max_length=255), TieredFeatureViewPreferenceSourceLengthRule(max_length=86400), TieredFeatureViewPreferenceTagsLimitRule(max_count=80, banned=[]), TieredFeatureViewPreferenceGraceDaysRangeRule(min=255, max=3600)],
    )


class TieredFeatureViewPreferenceStore(Protocol):
    """Keeps tiered feature view preferences by code."""

    def find(self, code: str) -> TieredFeatureViewPreference | None: ...

    def save(self, item: TieredFeatureViewPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredFeatureViewPreference]: ...


@dataclass
class MemoryTieredFeatureViewPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredFeatureViewPreference]
    order: list[str]

    def find(self, code: str) -> TieredFeatureViewPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredFeatureViewPreference) -> None:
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

    def list(self) -> list[TieredFeatureViewPreference]:
        out: list[TieredFeatureViewPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_feature_view_preference_store() -> TieredFeatureViewPreferenceStore:
    return MemoryTieredFeatureViewPreferenceStore(items={}, order=[])


@dataclass
class CachedTieredFeatureViewPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredFeatureViewPreferenceStore
    entries: dict[str, TieredFeatureViewPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredFeatureViewPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredFeatureViewPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredFeatureViewPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredFeatureViewPreference]:
        return self.inner.list()


def new_cached_tiered_feature_view_preference_store(
    inner: MemoryTieredFeatureViewPreferenceStore,
    ttl: int,
    clock: Clock,
) -> TieredFeatureViewPreferenceStore:
    return CachedTieredFeatureViewPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredFeatureViewPreferenceQuery:
    """Selects tiered feature view preferences. Empty fields match all."""

    source: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredFeatureViewPreference) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredFeatureViewPreference]) -> list[TieredFeatureViewPreference]:
        matched: list[TieredFeatureViewPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_feature_view_preferences(
    store: TieredFeatureViewPreferenceStore,
    query: TieredFeatureViewPreferenceQuery,
) -> list[TieredFeatureViewPreference]:
    return query.apply(store.list())


@dataclass
class TieredFeatureViewPreferenceView:
    """How screens and exports show a tiered feature view preference."""

    code_text: str
    title: str
    source_text: str
    summary: str
    job_id: str
    ratio: str
    budget_text: str
    pinned_text: str
    archived_text: str
    grace_days_text: str
    status_label: str


def to_tiered_feature_view_preference_view(item: TieredFeatureViewPreference) -> TieredFeatureViewPreferenceView:
    return TieredFeatureViewPreferenceView(
        code_text=item.code,
        title=item.title,
        source_text=item.source,
        summary=truncate(item.summary, 80),
        job_id=item.job_id,
        ratio=format(item.ratio, ".2f"),
        budget_text=format(item.budget, ".2f"),
        pinned_text=f"{item.pinned}",
        archived_text=f"{item.archived}",
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_feature_view_preference_views(
    items: list[TieredFeatureViewPreference],
) -> list[TieredFeatureViewPreferenceView]:
    views: list[TieredFeatureViewPreferenceView] = []
    for item in items:
        views.append(to_tiered_feature_view_preference_view(item))
    return views


def sum_tiered_feature_view_preference_view(view: TieredFeatureViewPreferenceView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_budget = float(view.budget_text)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_ratio + parsed_budget + float(parsed_grace_days)


@dataclass
class TieredFeatureViewPreferenceDesk:
    """Moves tiered feature view preferences through their life cycle and keeps a journal of what it did."""

    store: TieredFeatureViewPreferenceStore
    validator: TieredFeatureViewPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered feature view preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredFeatureViewPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered feature view preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredFeatureViewPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_tiered_feature_view_preference_desk(
    store: TieredFeatureViewPreferenceStore,
    clock: Clock,
) -> TieredFeatureViewPreferenceDesk:
    return TieredFeatureViewPreferenceDesk(
        store=store,
        validator=default_tiered_feature_view_preference_validator(),
        clock=clock,
        journal=[],
    )


def tiered_feature_view_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_tiered_feature_view_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_feature_view_preference_code(code: str) -> str:
    """Puts a tiered feature view preference code in its canonical TFVP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TFVP-"):
        return clean
    return f"TFVP-{clean.replace(' ', '-')}"
