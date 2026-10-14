"""Mirror notebook workflow status: reads acme.datahub.v1.NotebookWorkflowService/PauseNotebookWorkflow and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.assets.v1 import fixed_asset_service_pb2 as assets_v1_fixed_asset_service_pb2
from acme.assets.v1 import fixed_asset_service_pb2_grpc as assets_v1_fixed_asset_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.community.v1 import forum_query_service_pb2 as community_v1_forum_query_service_pb2
from acme.community.v1 import forum_query_service_pb2_grpc as community_v1_forum_query_service_pb2_grpc
from acme.datahub.v1 import notebook_workflow_service_pb2 as datahub_v1_notebook_workflow_service_pb2
from acme.datahub.v1 import notebook_workflow_service_pb2_grpc as datahub_v1_notebook_workflow_service_pb2_grpc
from acme.keymanagement.v1 import crypto_key_query_service_pb2 as keymanagement_v1_crypto_key_query_service_pb2
from acme.keymanagement.v1 import (
    crypto_key_query_service_pb2_grpc as keymanagement_v1_crypto_key_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorNotebookWorkflowStatusRecord:
    """What mirror_notebook_workflow_status keeps of each PauseNotebookWorkflow response."""

    status: str
    message: str


class MirrorNotebookWorkflowStatusDestination(Protocol):
    """Where mirror_notebook_workflow_status hands each record."""

    async def forward(self, record: MirrorNotebookWorkflowStatusRecord) -> None: ...


class MirrorNotebookWorkflowStatusCryptoKeyQuery:
    """Writes records to acme.keymanagement.v1.CryptoKeyQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = keymanagement_v1_crypto_key_query_service_pb2_grpc.CryptoKeyQueryServiceStub(channel)

    async def forward(self, record: MirrorNotebookWorkflowStatusRecord) -> None:
        await self.stub.FindCryptoKeys(
            keymanagement_v1_crypto_key_query_service_pb2.FindCryptoKeysRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.status),
                filter=keymanagement_v1_crypto_key_query_service_pb2.FindCryptoKeysRequest.Filter(
                    owner_id=record.message,
                ),
            ),
            timeout=10,
        )


class MirrorNotebookWorkflowStatusForumQuery:
    """Passes records to acme.community.v1.ForumQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = community_v1_forum_query_service_pb2_grpc.ForumQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: MirrorNotebookWorkflowStatusRecord) -> None:
        await self.stub.BrowseForums(
            community_v1_forum_query_service_pb2.BrowseForumsRequest(
                filter=community_v1_forum_query_service_pb2.BrowseForumsRequest.Filter(
                    owner_id=record.message,
                    region=record.status,
                ),
            ),
            timeout=10,
        )


class MirrorNotebookWorkflowStatusFixedAsset:
    """Passes records to acme.assets.v1.FixedAssetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = assets_v1_fixed_asset_service_pb2_grpc.FixedAssetServiceStub(channel)

    @retry_transient
    async def forward(self, record: MirrorNotebookWorkflowStatusRecord) -> None:
        await self.stub.ListFixedAssets(
            assets_v1_fixed_asset_service_pb2.ListFixedAssetsRequest(
                filter=assets_v1_fixed_asset_service_pb2.ListFixedAssetsRequest.Filter(owner_id=record.message),
            ),
            timeout=10,
        )


async def mirror_notebook_workflow_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.NotebookWorkflowService/PauseNotebookWorkflow and hands what it keeps to the sink of
    its kind.
    """
    origin = datahub_v1_notebook_workflow_service_pb2_grpc.NotebookWorkflowServiceStub(channel)
    got = await origin.PauseNotebookWorkflow(
        datahub_v1_notebook_workflow_service_pb2.PauseNotebookWorkflowRequest(notebook_id="nightly-mirror-notebook-workflow-status"),
        timeout=10,
    )
    row = MirrorNotebookWorkflowStatusRecord(
        status=normalize(got.result.status),
        message=got.outcome.message,
    )
    await act_on_mirror_notebook_workflow_status(channel, "crypto-key-query", row)


async def act_on_mirror_notebook_workflow_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: MirrorNotebookWorkflowStatusRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "crypto-key-query": lambda: MirrorNotebookWorkflowStatusCryptoKeyQuery(channel).forward(record),
        "forum-query": lambda: MirrorNotebookWorkflowStatusForumQuery(channel).forward(record),
        "fixed-asset": lambda: MirrorNotebookWorkflowStatusFixedAsset(channel).forward(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
