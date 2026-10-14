"""Adaptive consumer lag plans: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.checkpoint.lenient_topic_summary import (
    LenientTopicSummary,
    classify_lenient_topic_summary,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AdaptiveConsumerLagPlanStatus(StrEnum):
    """Where a adaptive consumer lag plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveConsumerLagPlan:
    """A adaptive consumer lag plan as the consumer lag team keeps it."""

    code: str
    label: str
    attributes: dict[str, str]
    job_id: str
    country: str
    drift: float
    timezone: str
    dataset_id: str
    region: str
    priority: int
    external_ref: str
    status: AdaptiveConsumerLagPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConsumerLagPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConsumerLagPlanStatus) -> bool:
        match self.status:
            case AdaptiveConsumerLagPlanStatus.CREATED:
                return next_ == AdaptiveConsumerLagPlanStatus.VALIDATED
            case AdaptiveConsumerLagPlanStatus.VALIDATED:
                return next_ == AdaptiveConsumerLagPlanStatus.PUBLISHED
            case AdaptiveConsumerLagPlanStatus.PUBLISHED:
                match next_:
                    case AdaptiveConsumerLagPlanStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveConsumerLagPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive consumer lag plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive consumer lag plan'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(self.drift - float(self.priority), 2)

    def copy(self) -> AdaptiveConsumerLagPlan:
        return AdaptiveConsumerLagPlan(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            job_id=self.job_id,
            country=self.country,
            drift=self.drift,
            timezone=self.timezone,
            dataset_id=self.dataset_id,
            region=self.region,
            priority=self.priority,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_consumer_lag_plan(code: str, label: str) -> AdaptiveConsumerLagPlan:
    """Starts a adaptive consumer lag plan in status created."""
    return AdaptiveConsumerLagPlan(
        code=code,
        label=label,
        attributes={},
        job_id="",
        country="",
        drift=0.0,
        timezone="",
        dataset_id="",
        region="",
        priority=0,
        external_ref="",
        status=AdaptiveConsumerLagPlanStatus.CREATED,
    )


class AdaptiveConsumerLagPlanRule(Protocol):
    """A rule a adaptive consumer lag plan must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveConsumerLagPlan) -> list[str]: ...


@dataclass
class AdaptiveConsumerLagPlanJobIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsumerLagPlan) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsumerLagPlanRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveConsumerLagPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConsumerLagPlanAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: AdaptiveConsumerLagPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is too long"]
        return []


@dataclass
class AdaptiveConsumerLagPlanValidator:
    """Runs every rule of a adaptive consumer lag plan."""

    rules: list[AdaptiveConsumerLagPlanRule]

    def validate(self, item: AdaptiveConsumerLagPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveConsumerLagPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveConsumerLagPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_consumer_lag_plan_validator() -> AdaptiveConsumerLagPlanValidator:
    return AdaptiveConsumerLagPlanValidator(
        rules=[AdaptiveConsumerLagPlanJobIdLengthRule(max_length=86400), AdaptiveConsumerLagPlanRequiredLabelRule(message="adaptive consumer lag plan needs an entry"), AdaptiveConsumerLagPlanAllowedExternalRefRule(allowed=["manual"])],
    )


class AdaptiveConsumerLagPlanStore(Protocol):
    """Keeps adaptive consumer lag plans by code."""

    def find(self, code: str) -> AdaptiveConsumerLagPlan | None: ...

    def save(self, item: AdaptiveConsumerLagPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveConsumerLagPlan]: ...


@dataclass
class MemoryAdaptiveConsumerLagPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveConsumerLagPlan]
    order: list[str]

    def find(self, code: str) -> AdaptiveConsumerLagPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveConsumerLagPlan) -> None:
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

    def list(self) -> list[AdaptiveConsumerLagPlan]:
        out: list[AdaptiveConsumerLagPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_consumer_lag_plan_store() -> AdaptiveConsumerLagPlanStore:
    return MemoryAdaptiveConsumerLagPlanStore(items={}, order=[])


@dataclass
class CachedAdaptiveConsumerLagPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveConsumerLagPlanStore
    entries: dict[str, AdaptiveConsumerLagPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveConsumerLagPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveConsumerLagPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveConsumerLagPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveConsumerLagPlan]:
        return self.inner.list()


def new_cached_adaptive_consumer_lag_plan_store(
    inner: MemoryAdaptiveConsumerLagPlanStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveConsumerLagPlanStore:
    return CachedAdaptiveConsumerLagPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveConsumerLagPlanQuery:
    """Selects adaptive consumer lag plans. Empty fields match all."""

    country: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveConsumerLagPlan) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveConsumerLagPlan]) -> list[AdaptiveConsumerLagPlan]:
        matched: list[AdaptiveConsumerLagPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_consumer_lag_plans(
    store: AdaptiveConsumerLagPlanStore,
    query: AdaptiveConsumerLagPlanQuery,
) -> list[AdaptiveConsumerLagPlan]:
    return query.apply(store.list())


@dataclass
class AdaptiveConsumerLagPlanWorkflow:
    """Moves adaptive consumer lag plans through their life cycle and keeps a journal of what it did."""

    store: AdaptiveConsumerLagPlanStore
    validator: AdaptiveConsumerLagPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive consumer lag plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveConsumerLagPlanStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive consumer lag plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveConsumerLagPlanStatus.RETIRED)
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


def new_adaptive_consumer_lag_plan_workflow(
    store: AdaptiveConsumerLagPlanStore,
    clock: Clock,
) -> AdaptiveConsumerLagPlanWorkflow:
    return AdaptiveConsumerLagPlanWorkflow(
        store=store,
        validator=default_adaptive_consumer_lag_plan_validator(),
        clock=clock,
        journal=[],
    )


def adaptive_consumer_lag_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_adaptive_consumer_lag_plan_code(code: str) -> str:
    """Puts a adaptive consumer lag plan code in its canonical ACLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ACLP-"):
        return clean
    return f"ACLP-{clean.replace(' ', '-')}"


def merge_adaptive_consumer_lag_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_consumer_lag_plan_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_lenient_topic_summaries_for_plan(items: list[LenientTopicSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_adaptive_consumer_lag_plans_from_summary(
    items: list[LenientTopicSummary],
) -> list[AdaptiveConsumerLagPlan]:
    out: list[AdaptiveConsumerLagPlan] = []
    for item in items:
        derived = new_adaptive_consumer_lag_plan(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_adaptive_consumer_lag_plan(item: AdaptiveConsumerLagPlan) -> str:
    return classify_lenient_topic_summary(item.effective_volume())
