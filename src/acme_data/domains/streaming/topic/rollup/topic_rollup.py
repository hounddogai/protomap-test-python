"""Topic rollups: the record, its policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.streaming.replay.replay_exception.regional_replay_audit import classify_regional_replay_audit
from acme_data.domains.streaming.replay.replay_exception.tiered_replay_record import TieredReplayRecord
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TopicRollupStatus(StrEnum):
    """Where a topic rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TopicRollup:
    """A topic rollup as the topic team keeps it."""

    code: str
    name: str
    column: str
    pinned: bool
    phone: str
    revision: int
    attributes: dict[str, str]
    status: TopicRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TopicRollupStatus) -> bool:
        match self.status:
            case TopicRollupStatus.CREATED:
                return next_ == TopicRollupStatus.PUBLISHED
            case TopicRollupStatus.VALIDATED:
                return next_ == TopicRollupStatus.PUBLISHED or next_ == TopicRollupStatus.RETIRED
            case TopicRollupStatus.PUBLISHED:
                return next_ == TopicRollupStatus.RETIRED
        return False

    def move_to(self, next_: TopicRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> TopicRollup:
        return TopicRollup(
            code=self.code,
            name=self.name,
            column=self.column,
            pinned=self.pinned,
            phone=self.phone,
            revision=self.revision,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_topic_rollup(code: str, name: str) -> TopicRollup:
    """Starts a topic rollup in status created."""
    return TopicRollup(
        code=code,
        name=name,
        column="",
        pinned=False,
        phone="",
        revision=0,
        attributes={},
        status=TopicRollupStatus.CREATED,
    )


def topic_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def topic_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25381.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25381.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_topic_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_topic_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tiered_replay_records_for_rollup(items: list[TieredReplayRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_topic_rollups_from_record(items: list[TieredReplayRecord]) -> list[TopicRollup]:
    out: list[TopicRollup] = []
    for item in items:
        derived = new_topic_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_topic_rollup(item: TopicRollup) -> str:
    return classify_regional_replay_audit(item.measured_value())
