"""Lenient cache entry preferences: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientCacheEntryPreferenceStatus(StrEnum):
    """Where a lenient cache entry preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientCacheEntryPreference:
    """A lenient cache entry preference. Its code is unique within a tenant."""

    code: str
    title: str
    region: str
    segment: str
    owner_id: str
    tags: list[str]
    ratio: float
    country: str
    model_id: str
    channel: str
    status: LenientCacheEntryPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCacheEntryPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientCacheEntryPreferenceStatus) -> bool:
        match self.status:
            case LenientCacheEntryPreferenceStatus.NEW:
                return next_ == LenientCacheEntryPreferenceStatus.DONE
            case LenientCacheEntryPreferenceStatus.QUEUED:
                return next_ == LenientCacheEntryPreferenceStatus.DONE or next_ == LenientCacheEntryPreferenceStatus.FAILED
            case LenientCacheEntryPreferenceStatus.RUNNING:
                match next_:
                    case LenientCacheEntryPreferenceStatus.DONE | LenientCacheEntryPreferenceStatus.FAILED:
                        return True
                return False
            case LenientCacheEntryPreferenceStatus.DONE:
                return next_ == LenientCacheEntryPreferenceStatus.FAILED
        return False

    def move_to(self, next_: LenientCacheEntryPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient cache entry preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient cache entry preference'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> LenientCacheEntryPreference:
        return LenientCacheEntryPreference(
            code=self.code,
            title=self.title,
            region=self.region,
            segment=self.segment,
            owner_id=self.owner_id,
            tags=self.tags,
            ratio=self.ratio,
            country=self.country,
            model_id=self.model_id,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_cache_entry_preference(code: str, title: str) -> LenientCacheEntryPreference:
    """Starts a lenient cache entry preference in status new."""
    return LenientCacheEntryPreference(
        code=code,
        title=title,
        region="",
        segment="",
        owner_id="",
        tags=[],
        ratio=0.0,
        country="",
        model_id="",
        channel="",
        status=LenientCacheEntryPreferenceStatus.NEW,
    )


class LenientCacheEntryPreferenceRule(Protocol):
    """A rule a lenient cache entry preference must pass. Check returns its problems, or none."""

    def check(self, item: LenientCacheEntryPreference) -> list[str]: ...


@dataclass
class LenientCacheEntryPreferenceRequiredRegionRule:
    message: str

    def check(self, item: LenientCacheEntryPreference) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCacheEntryPreferenceRequiredTitleRule:
    message: str

    def check(self, item: LenientCacheEntryPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCacheEntryPreferenceRegionLengthRule:
    max_length: int

    def check(self, item: LenientCacheEntryPreference) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCacheEntryPreferenceTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: LenientCacheEntryPreference) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class LenientCacheEntryPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: LenientCacheEntryPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCacheEntryPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: LenientCacheEntryPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientCacheEntryPreferenceValidator:
    """Runs every rule of a lenient cache entry preference."""

    rules: list[LenientCacheEntryPreferenceRule]

    def validate(self, item: LenientCacheEntryPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientCacheEntryPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCacheEntryPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_cache_entry_preference_validator() -> LenientCacheEntryPreferenceValidator:
    return LenientCacheEntryPreferenceValidator(
        rules=[LenientCacheEntryPreferenceRequiredRegionRule(message="lenient cache entry preference needs this field"), LenientCacheEntryPreferenceRequiredTitleRule(message="lenient cache entry preference needs an entry"), LenientCacheEntryPreferenceRegionLengthRule(max_length=3600), LenientCacheEntryPreferenceTagsLimitRule(max_count=3600, banned=["primary"]), LenientCacheEntryPreferenceCodeLengthRule(max_length=86400), LenientCacheEntryPreferenceCodePrefixRule(prefix="X")],
    )


class LenientCacheEntryPreferenceStore(Protocol):
    """Keeps lenient cache entry preferences by code."""

    def find(self, code: str) -> LenientCacheEntryPreference | None: ...

    def save(self, item: LenientCacheEntryPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCacheEntryPreference]: ...


@dataclass
class MemoryLenientCacheEntryPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCacheEntryPreference]
    order: list[str]

    def find(self, code: str) -> LenientCacheEntryPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCacheEntryPreference) -> None:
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

    def list(self) -> list[LenientCacheEntryPreference]:
        out: list[LenientCacheEntryPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_cache_entry_preference_store() -> LenientCacheEntryPreferenceStore:
    return MemoryLenientCacheEntryPreferenceStore(items={}, order=[])


@dataclass
class CachedLenientCacheEntryPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCacheEntryPreferenceStore
    entries: dict[str, LenientCacheEntryPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCacheEntryPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCacheEntryPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCacheEntryPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCacheEntryPreference]:
        return self.inner.list()


def new_cached_lenient_cache_entry_preference_store(
    inner: MemoryLenientCacheEntryPreferenceStore,
    ttl: int,
    clock: Clock,
) -> LenientCacheEntryPreferenceStore:
    return CachedLenientCacheEntryPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCacheEntryPreferenceQuery:
    """Selects lenient cache entry preferences. Empty fields match all."""

    region: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCacheEntryPreference) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCacheEntryPreference]) -> list[LenientCacheEntryPreference]:
        matched: list[LenientCacheEntryPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_cache_entry_preferences(
    store: LenientCacheEntryPreferenceStore,
    query: LenientCacheEntryPreferenceQuery,
) -> list[LenientCacheEntryPreference]:
    return query.apply(store.list())


@dataclass
class LenientCacheEntryPreferenceView:
    """How screens and exports show a lenient cache entry preference."""

    code: str
    title: str
    region: str
    segment_text: str
    owner_id: str
    ratio_text: str
    country: str
    model_id: str
    channel: str
    status_label: str


def to_lenient_cache_entry_preference_view(item: LenientCacheEntryPreference) -> LenientCacheEntryPreferenceView:
    return LenientCacheEntryPreferenceView(
        code=item.code,
        title=item.title,
        region=truncate(item.region, 40),
        segment_text=item.segment,
        owner_id=item.owner_id,
        ratio_text=format(item.ratio, ".2f"),
        country=item.country,
        model_id=truncate(item.model_id, 120),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_cache_entry_preference_views(
    items: list[LenientCacheEntryPreference],
) -> list[LenientCacheEntryPreferenceView]:
    views: list[LenientCacheEntryPreferenceView] = []
    for item in items:
        views.append(to_lenient_cache_entry_preference_view(item))
    return views


def sum_lenient_cache_entry_preference_view(view: LenientCacheEntryPreferenceView) -> float:
    parsed_ratio = float(view.ratio_text)
    return parsed_ratio


@dataclass
class LenientCacheEntryPreferenceReport:
    """Totals of lenient cache entry preferences by region."""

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


def build_lenient_cache_entry_preference_report(
    title: str,
    items: list[LenientCacheEntryPreference],
    clock: Clock,
) -> LenientCacheEntryPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientCacheEntryPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientCacheEntryPreferenceManager:
    """Moves lenient cache entry preferences through their life cycle and keeps a journal of what it did."""

    store: LenientCacheEntryPreferenceStore
    validator: LenientCacheEntryPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient cache entry preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientCacheEntryPreferenceStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient cache entry preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientCacheEntryPreferenceStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_lenient_cache_entry_preference_manager(
    store: LenientCacheEntryPreferenceStore,
    clock: Clock,
) -> LenientCacheEntryPreferenceManager:
    return LenientCacheEntryPreferenceManager(
        store=store,
        validator=default_lenient_cache_entry_preference_validator(),
        clock=clock,
        journal=[],
    )


def lenient_cache_entry_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def lenient_cache_entry_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
