"""Minimal MCP client: get an OAuth token, connect, list tools, call one tool.

Environment variables (all from the CloudFormation stack outputs):
  TOKEN_ENDPOINT, CLIENT_ID, CLIENT_SECRET, MCP_URL
Requires Python 3.10+ and the MCP Python SDK 2.x.
Run:  uv run --with "mcp>=2" python mcp_client.py
"""
import asyncio
import os

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


def get_token() -> str:
    resp = httpx2.post(
        os.environ["TOKEN_ENDPOINT"],
        data={
            "grant_type": "client_credentials",
            "client_id": os.environ["CLIENT_ID"],
            "client_secret": os.environ["CLIENT_SECRET"],
        },
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


async def main() -> None:
    headers = {"Authorization": f"Bearer {get_token()}"}
    async with httpx2.AsyncClient(headers=headers, timeout=120) as http_client:
        async with streamable_http_client(os.environ["MCP_URL"], http_client=http_client) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                tools = await session.list_tools()
                print("tools:", ", ".join(t.name for t in tools.tools))
                result = await session.call_tool("ClusterHealthTool", {})
                print("ClusterHealthTool:", result.content[0].text[:300])


asyncio.run(main())
