"""Topic manifests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TopicManifestStatus(StrEnum):
    """Where a topic manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TopicManifest:
    """One topic manifest, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    dataset_id: str
    bytes_scanned: int
    status: TopicManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TopicManifestStatus) -> bool:
        match self.status:
            case TopicManifestStatus.NEW:
                return next_ == TopicManifestStatus.QUEUED or next_ == TopicManifestStatus.RUNNING
            case TopicManifestStatus.QUEUED:
                match next_:
                    case TopicManifestStatus.RUNNING | TopicManifestStatus.FAILED:
                        return True
                return False
            case TopicManifestStatus.RUNNING:
                return next_ == TopicManifestStatus.FAILED
            case TopicManifestStatus.DONE:
                return next_ == TopicManifestStatus.FAILED
        return False

    def move_to(self, next_: TopicManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.bytes_scanned) + self.ratio, 2)

    def copy(self) -> TopicManifest:
        return TopicManifest(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            dataset_id=self.dataset_id,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_topic_manifest(code: str, label: str) -> TopicManifest:
    """Starts a topic manifest in status new."""
    return TopicManifest(
        code=code,
        label=label,
        ratio=0.0,
        dataset_id="",
        bytes_scanned=0,
        status=TopicManifestStatus.NEW,
    )


class TopicManifestRule(Protocol):
    """A rule a topic manifest must pass. Check returns its problems, or none."""

    def check(self, item: TopicManifest) -> list[str]: ...


@dataclass
class TopicManifestCodeLengthRule:
    max_length: int

    def check(self, item: TopicManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicManifestDatasetIdLengthRule:
    max_length: int

    def check(self, item: TopicManifest) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicManifestCodePrefixRule:
    prefix: str

    def check(self, item: TopicManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TopicManifestLabelLengthRule:
    max_length: int

    def check(self, item: TopicManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicManifestValidator:
    """Runs every rule of a topic manifest."""

    rules: list[TopicManifestRule]

    def validate(self, item: TopicManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_manifest_validator() -> TopicManifestValidator:
    return TopicManifestValidator(
        rules=[TopicManifestCodeLengthRule(max_length=3600), TopicManifestDatasetIdLengthRule(max_length=255), TopicManifestCodePrefixRule(prefix="OPS"), TopicManifestLabelLengthRule(max_length=80)],
    )


class TopicManifestStore(Protocol):
    """Keeps topic manifests by code."""

    def find(self, code: str) -> TopicManifest | None: ...

    def save(self, item: TopicManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicManifest]: ...


@dataclass
class MemoryTopicManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicManifest]
    order: list[str]

    def find(self, code: str) -> TopicManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicManifest) -> None:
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

    def list(self) -> list[TopicManifest]:
        out: list[TopicManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_manifest_store() -> TopicManifestStore:
    return MemoryTopicManifestStore(items={}, order=[])


@dataclass
class CachedTopicManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicManifestStore
    entries: dict[str, TopicManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicManifest]:
        return self.inner.list()


def new_cached_topic_manifest_store(inner: MemoryTopicManifestStore, ttl: int, clock: Clock) -> TopicManifestStore:
    return CachedTopicManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicManifestQuery:
    """Selects topic manifests. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicManifest]) -> list[TopicManifest]:
        matched: list[TopicManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_manifests(store: TopicManifestStore, query: TopicManifestQuery) -> list[TopicManifest]:
    return query.apply(store.list())


@dataclass
class TopicManifestView:
    """How screens and exports show a topic manifest."""

    code: str
    label: str
    ratio: str
    dataset_id_text: str
    bytes_scanned: str
    status_label: str


def to_topic_manifest_view(item: TopicManifest) -> TopicManifestView:
    return TopicManifestView(
        code=item.code,
        label=item.label,
        ratio=format(item.ratio, ".2f"),
        dataset_id_text=item.dataset_id,
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_topic_manifest_views(items: list[TopicManifest]) -> list[TopicManifestView]:
    views: list[TopicManifestView] = []
    for item in items:
        views.append(to_topic_manifest_view(item))
    return views


def sum_topic_manifest_view(view: TopicManifestView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_ratio + float(parsed_bytes_scanned)


@dataclass
class TopicManifestWorkflow:
    """Moves topic manifests through their life cycle and keeps a journal of what it did."""

    store: TopicManifestStore
    validator: TopicManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicManifestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicManifestStatus.FAILED)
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


def new_topic_manifest_workflow(store: TopicManifestStore, clock: Clock) -> TopicManifestWorkflow:
    return TopicManifestWorkflow(store=store, validator=default_topic_manifest_validator(), clock=clock, journal=[])


def topic_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 859.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 859.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_topic_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_topic_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_topic_manifest(score: float) -> str:
    """Names the band a topic manifest score falls in."""
    if score < 39.7:
        return "critical"
    if score < 55.6:
        return "minimal"
    if score < 81.4:
        return "ok"
    if score < 94.0:
        return "low"
    return "elevated"
