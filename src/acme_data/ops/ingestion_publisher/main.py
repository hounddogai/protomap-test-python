"""Command ingestion-publisher publishers ingestion's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.ingestion_publisher.sync_search_index_id import sync_search_index_id
from acme_data.ops.ingestion_publisher.export_lineage_edge_options_source import export_lineage_edge_options_source
from acme_data.ops.ingestion_publisher.settle_metric_series_name import settle_metric_series_name
from acme_data.ops.ingestion_publisher.export_impact_subject import export_impact_subject
from acme_data.ops.ingestion_publisher.mirror_lineage_edges_timezone import mirror_lineage_edges_timezone
from acme_data.ops.ingestion_publisher.propagate_impact_options_subject import propagate_impact_options_subject
from acme_data.ops.ingestion_publisher.carry_notification_eligibility_message import (
    carry_notification_eligibility_message,
)
from acme_data.ops.ingestion_publisher.propagate_billing_accounts_message import propagate_billing_accounts_message
from acme_data.ops.ingestion_publisher.propagate_job_openings_token import propagate_job_openings_token
from acme_data.ops.ingestion_publisher.export_certificate_status import export_certificate_status
from acme_data.ops.ingestion_publisher.replay_user_id import replay_user_id
from acme_data.ops.ingestion_publisher.carry_ticket_status import carry_ticket_status
from acme_data.ops.ingestion_publisher.route_feature_view_workflow_id import route_feature_view_workflow_id
from acme_data.ops.ingestion_publisher.sync_funnels_token import sync_funnels_token
from acme_data.ops.ingestion_publisher.sync_data_shares_status import sync_data_shares_status
from acme_data.ops.ingestion_publisher.push_concession_stand_id import push_concession_stand_id
from acme_data.ops.ingestion_publisher.mirror_customer_decision_status import mirror_customer_decision_status
from acme_data.ops.ingestion_publisher.backfill_household_workflow_id import backfill_household_workflow_id
from acme_data.ops.ingestion_publisher.hand_off_workspace_events_status import hand_off_workspace_events_status
from acme_data.ops.ingestion_publisher.route_lineage_node_workflow_id import route_lineage_node_workflow_id

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("ingestion-publisher starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await sync_search_index_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync search index id failed: %s", error)
            failed += 1
        try:
            await export_lineage_edge_options_source(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export lineage edge options source failed: %s", error)
            failed += 1
        try:
            await settle_metric_series_name(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle metric series name failed: %s", error)
            failed += 1
        try:
            await export_impact_subject(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export impact subject failed: %s", error)
            failed += 1
        try:
            await mirror_lineage_edges_timezone(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror lineage edges timezone failed: %s", error)
            failed += 1
        try:
            await propagate_impact_options_subject(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate impact options subject failed: %s", error)
            failed += 1
        try:
            await carry_notification_eligibility_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry notification eligibility message failed: %s", error)
            failed += 1
        try:
            await propagate_billing_accounts_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate billing accounts message failed: %s", error)
            failed += 1
        try:
            await propagate_job_openings_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate job openings token failed: %s", error)
            failed += 1
        try:
            await export_certificate_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export certificate status failed: %s", error)
            failed += 1
        try:
            await replay_user_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay user id failed: %s", error)
            failed += 1
        try:
            await carry_ticket_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry ticket status failed: %s", error)
            failed += 1
        try:
            await route_feature_view_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route feature view workflow id failed: %s", error)
            failed += 1
        try:
            await sync_funnels_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync funnels token failed: %s", error)
            failed += 1
        try:
            await sync_data_shares_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync data shares status failed: %s", error)
            failed += 1
        try:
            await push_concession_stand_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push concession stand id failed: %s", error)
            failed += 1
        try:
            await mirror_customer_decision_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror customer decision status failed: %s", error)
            failed += 1
        try:
            await backfill_household_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill household workflow id failed: %s", error)
            failed += 1
        try:
            await hand_off_workspace_events_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off workspace events status failed: %s", error)
            failed += 1
        try:
            await route_lineage_node_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route lineage node workflow id failed: %s", error)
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
