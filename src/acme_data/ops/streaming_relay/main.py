"""Command streaming-relay relays streaming's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.streaming_relay.copy_pipeline_workflow_status import copy_pipeline_workflow_status
from acme_data.ops.streaming_relay.replay_data_schema_rates_id import replay_data_schema_rates_id
from acme_data.ops.streaming_relay.hand_off_preference_status import hand_off_preference_status
from acme_data.ops.streaming_relay.relay_document_id import relay_document_id
from acme_data.ops.streaming_relay.propagate_notifications_status import propagate_notifications_status
from acme_data.ops.streaming_relay.relay_registered_models_message import relay_registered_models_message
from acme_data.ops.streaming_relay.carry_box_office_sale_number import carry_box_office_sale_number
from acme_data.ops.streaming_relay.route_pipeline_report_message import route_pipeline_report_message
from acme_data.ops.streaming_relay.sync_annotation_id import sync_annotation_id
from acme_data.ops.streaming_relay.carry_users_status import carry_users_status
from acme_data.ops.streaming_relay.mirror_consent_record_source import mirror_consent_record_source
from acme_data.ops.streaming_relay.relay_dataset_status import relay_dataset_status
from acme_data.ops.streaming_relay.export_data_schema_id import export_data_schema_id
from acme_data.ops.streaming_relay.export_recommendation_model_message import export_recommendation_model_message
from acme_data.ops.streaming_relay.hand_off_lineage_edge_workflow_message import hand_off_lineage_edge_workflow_message
from acme_data.ops.streaming_relay.push_registered_model_workflow_id import push_registered_model_workflow_id
from acme_data.ops.streaming_relay.forward_cohort_id import forward_cohort_id
from acme_data.ops.streaming_relay.mirror_forecast_model_message import mirror_forecast_model_message
from acme_data.ops.streaming_relay.forward_notification_id import forward_notification_id
from acme_data.ops.streaming_relay.hand_off_consent_record_workflow_source import (
    hand_off_consent_record_workflow_source,
)
from acme_data.ops.streaming_relay.route_users_id import route_users_id
from acme_data.ops.streaming_relay.carry_get_yards_token import carry_get_yards_token
from acme_data.ops.streaming_relay.carry_labeling_task_rules_subject import carry_labeling_task_rules_subject
from acme_data.ops.streaming_relay.forward_forecast_model_id import forward_forecast_model_id
from acme_data.ops.streaming_relay.push_media_asset_id import push_media_asset_id
from acme_data.ops.streaming_relay.mirror_broadcasts_token import mirror_broadcasts_token
from acme_data.ops.streaming_relay.carry_recommendation_model_id import carry_recommendation_model_id
from acme_data.ops.streaming_relay.propagate_contract_id import propagate_contract_id

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("streaming-relay starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await copy_pipeline_workflow_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy pipeline workflow status failed: %s", error)
            failed += 1
        try:
            await replay_data_schema_rates_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay data schema rates id failed: %s", error)
            failed += 1
        try:
            await hand_off_preference_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off preference status failed: %s", error)
            failed += 1
        try:
            await relay_document_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay document id failed: %s", error)
            failed += 1
        try:
            await propagate_notifications_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate notifications status failed: %s", error)
            failed += 1
        try:
            await relay_registered_models_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay registered models message failed: %s", error)
            failed += 1
        try:
            await carry_box_office_sale_number(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry box office sale number failed: %s", error)
            failed += 1
        try:
            await route_pipeline_report_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route pipeline report message failed: %s", error)
            failed += 1
        try:
            await sync_annotation_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync annotation id failed: %s", error)
            failed += 1
        try:
            await carry_users_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry users status failed: %s", error)
            failed += 1
        try:
            await mirror_consent_record_source(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror consent record source failed: %s", error)
            failed += 1
        try:
            await relay_dataset_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay dataset status failed: %s", error)
            failed += 1
        try:
            await export_data_schema_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export data schema id failed: %s", error)
            failed += 1
        try:
            await export_recommendation_model_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export recommendation model message failed: %s", error)
            failed += 1
        try:
            await hand_off_lineage_edge_workflow_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off lineage edge workflow message failed: %s", error)
            failed += 1
        try:
            await push_registered_model_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push registered model workflow id failed: %s", error)
            failed += 1
        try:
            await forward_cohort_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward cohort id failed: %s", error)
            failed += 1
        try:
            await mirror_forecast_model_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror forecast model message failed: %s", error)
            failed += 1
        try:
            await forward_notification_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward notification id failed: %s", error)
            failed += 1
        try:
            await hand_off_consent_record_workflow_source(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off consent record workflow source failed: %s", error)
            failed += 1
        try:
            await route_users_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route users id failed: %s", error)
            failed += 1
        try:
            await carry_get_yards_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry get yards token failed: %s", error)
            failed += 1
        try:
            await carry_labeling_task_rules_subject(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry labeling task rules subject failed: %s", error)
            failed += 1
        try:
            await forward_forecast_model_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward forecast model id failed: %s", error)
            failed += 1
        try:
            await push_media_asset_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push media asset id failed: %s", error)
            failed += 1
        try:
            await mirror_broadcasts_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror broadcasts token failed: %s", error)
            failed += 1
        try:
            await carry_recommendation_model_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry recommendation model id failed: %s", error)
            failed += 1
        try:
            await propagate_contract_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate contract id failed: %s", error)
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
