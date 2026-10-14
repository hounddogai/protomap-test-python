"""Command experimentation-relay relays experimentation's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.experimentation_relay.push_admission_source import push_admission_source
from acme_data.ops.experimentation_relay.propagate_telemetry_reading_calculation_id import (
    propagate_telemetry_reading_calculation_id,
)
from acme_data.ops.experimentation_relay.sync_forums_id import sync_forums_id
from acme_data.ops.experimentation_relay.push_dataset_approval_id import push_dataset_approval_id
from acme_data.ops.experimentation_relay.push_video_visit_calculation_id import push_video_visit_calculation_id
from acme_data.ops.experimentation_relay.forward_feature_flag_name import forward_feature_flag_name
from acme_data.ops.experimentation_relay.sync_shows_timezone import sync_shows_timezone
from acme_data.ops.experimentation_relay.backfill_fan_sessions_id import backfill_fan_sessions_id
from acme_data.ops.experimentation_relay.sync_interaction_workflow_id import sync_interaction_workflow_id
from acme_data.ops.experimentation_relay.propagate_anomalies_message import propagate_anomalies_message
from acme_data.ops.experimentation_relay.export_dataset_versions_status import export_dataset_versions_status
from acme_data.ops.experimentation_relay.relay_chat_room_code import relay_chat_room_code
from acme_data.ops.experimentation_relay.mirror_customer_workflow_id import mirror_customer_workflow_id
from acme_data.ops.experimentation_relay.propagate_search_indexes_token import propagate_search_indexes_token
from acme_data.ops.experimentation_relay.push_feature_value_source import push_feature_value_source
from acme_data.ops.experimentation_relay.push_fixed_assets_id import push_fixed_assets_id
from acme_data.ops.experimentation_relay.propagate_households_message import propagate_households_message
from acme_data.ops.experimentation_relay.replay_customer_segment_import_description import (
    replay_customer_segment_import_description,
)

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("experimentation-relay starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await push_admission_source(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push admission source failed: %s", error)
            failed += 1
        try:
            await propagate_telemetry_reading_calculation_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate telemetry reading calculation id failed: %s", error)
            failed += 1
        try:
            await sync_forums_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync forums id failed: %s", error)
            failed += 1
        try:
            await push_dataset_approval_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push dataset approval id failed: %s", error)
            failed += 1
        try:
            await push_video_visit_calculation_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push video visit calculation id failed: %s", error)
            failed += 1
        try:
            await forward_feature_flag_name(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward feature flag name failed: %s", error)
            failed += 1
        try:
            await sync_shows_timezone(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync shows timezone failed: %s", error)
            failed += 1
        try:
            await backfill_fan_sessions_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill fan sessions id failed: %s", error)
            failed += 1
        try:
            await sync_interaction_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync interaction workflow id failed: %s", error)
            failed += 1
        try:
            await propagate_anomalies_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate anomalies message failed: %s", error)
            failed += 1
        try:
            await export_dataset_versions_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export dataset versions status failed: %s", error)
            failed += 1
        try:
            await relay_chat_room_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay chat room code failed: %s", error)
            failed += 1
        try:
            await mirror_customer_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror customer workflow id failed: %s", error)
            failed += 1
        try:
            await propagate_search_indexes_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate search indexes token failed: %s", error)
            failed += 1
        try:
            await push_feature_value_source(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push feature value source failed: %s", error)
            failed += 1
        try:
            await push_fixed_assets_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push fixed assets id failed: %s", error)
            failed += 1
        try:
            await propagate_households_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate households message failed: %s", error)
            failed += 1
        try:
            await replay_customer_segment_import_description(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay customer segment import description failed: %s", error)
            failed += 1
    return failed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", default=os.environ.get("ACME_MESH", "127.0.0.1:15001"))
    parser.add_argument("--tenant", required=True)
    args = parser.parse_args()
    raise SystemExit(1 if asyncio.run(run(args.mesh, args.tenant)) else 0)


if __name__ == "__main__":
    main()
