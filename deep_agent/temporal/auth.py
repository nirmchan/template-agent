"""Unified auth provider for Temporal gRPC (JWT) and agent HTTP (Bearer + Refresh)."""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

import httpx
import structlog

from deep_agent.temporal.config import temporal_config

logger = structlog.get_logger()


class TemporalAuthProvider:
    """Single auth wrapper for all Temporal connections.

    - temporal_metadata(): JWT for Temporal Server gRPC
    - agent_headers(): Bearer + Refresh for agent HTTP calls
    """

    def __init__(self) -> None:
        """Load auth settings from environment variables."""
        self._token_url = os.environ.get("TEMPORAL_AUTH_TOKEN_URL", "")
        self._client_id = os.environ.get("TEMPORAL_AUTH_CLIENT_ID", "")
        self._client_secret = os.environ.get("TEMPORAL_AUTH_CLIENT_SECRET", "")
        self._username = os.environ.get("TEMPORAL_AUTH_USERNAME", "")
        self._password = os.environ.get("TEMPORAL_AUTH_PASSWORD", "")
        self._scope = os.environ.get("TEMPORAL_AUTH_SCOPE", "openid email profile")
        self._agent_grant_type = os.environ.get("TEMPORAL_AUTH_GRANT_TYPE", "password")

        # Explicit on/off for Temporal Server auth. Unset -> auto-detect from
        # dedicated TEMPORAL_SERVER_* client credentials (pre-#520 behaviour).
        self._temporal_auth_flag = (
            os.environ.get("TEMPORAL_SERVER_AUTH_ENABLED", "").strip().lower()
        )
        self._temporal_grant_type = os.environ.get(
            "TEMPORAL_SERVER_GRANT_TYPE", "client_credentials"
        )
        self._temporal_client_id = os.environ.get("TEMPORAL_SERVER_CLIENT_ID", "")
        self._temporal_client_secret = os.environ.get(
            "TEMPORAL_SERVER_CLIENT_SECRET", ""
        )
        self._temporal_username = os.environ.get("TEMPORAL_SERVER_USERNAME", "")
        self._temporal_password = os.environ.get("TEMPORAL_SERVER_PASSWORD", "")

        self._agent_token: str = ""
        self._agent_refresh: str = ""
        self._agent_expires_at: float = 0

        self._temporal_token: str = ""
        self._temporal_expires_at: float = 0

        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        """True when auth credentials are configured."""
        return bool(self._token_url and self._client_id)

    async def agent_headers(self) -> dict[str, str]:
        """Bearer + Refresh headers for agent HTTP calls."""
        if not self.enabled:
            return {"Content-Type": "application/json"}

        async with self._lock:
            if time.time() > self._agent_expires_at - 60:
                await self._agent_token_grant()

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._agent_token}",
        }
        if self._agent_refresh:
            headers["X-User-Refresh-Token"] = self._agent_refresh
        return headers

    @property
    def temporal_auth_enabled(self) -> bool:
        """True when the Temporal Server should receive a JWT.

        ``TEMPORAL_SERVER_AUTH_ENABLED=true|1`` forces it on (required for the
        password grant), ``false|0`` forces it off. When unset, it is on only
        if dedicated TEMPORAL_SERVER_CLIENT_ID/SECRET are set and differ from
        the agent's TEMPORAL_AUTH_CLIENT_ID/SECRET.
        """
        if self._temporal_auth_flag in ("true", "1"):
            return True
        if self._temporal_auth_flag in ("false", "0"):
            return False
        if not self._temporal_client_id or not self._temporal_client_secret:
            return False
        if (
            self._temporal_client_id == self._client_id
            and self._temporal_client_secret == self._client_secret
        ):
            return False
        return True

    async def temporal_metadata(self) -> dict[str, str]:
        """JWT metadata for Temporal Server gRPC calls."""
        if not self.temporal_auth_enabled:
            return {}
        async with self._lock:
            if time.time() > self._temporal_expires_at - 60:
                await self._temporal_token_grant()
        return {"authorization": f"Bearer {self._temporal_token}"}

    async def _agent_token_grant(self) -> None:
        """Acquire token for agent HTTP calls (TEMPORAL_AUTH_GRANT_TYPE)."""
        grant_type = self._agent_grant_type
        logger.info(
            "agent_token_acquiring",
            token_url=self._token_url,
            grant_type=grant_type,
        )
        ssl_verify = temporal_config.ssl_verify

        data: dict[str, str] = {
            "grant_type": grant_type,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        }
        if grant_type == "password":
            data["username"] = self._username
            data["password"] = self._password
            data["scope"] = self._scope

        async with httpx.AsyncClient(timeout=15, verify=ssl_verify) as client:
            resp = await client.post(self._token_url, data=data)
            resp.raise_for_status()
            token: dict[str, Any] = resp.json()

        self._agent_token = token["access_token"]
        self._agent_refresh = token.get("refresh_token", "")
        self._agent_expires_at = time.time() + float(token.get("expires_in", 300))
        logger.info(
            "agent_token_acquired",
            expires_in=token.get("expires_in", 300),
        )

    async def _temporal_token_grant(self) -> None:
        """Acquire token for Temporal Server using configured grant type."""
        grant_type = self._temporal_grant_type
        logger.info(
            "temporal_token_acquiring",
            token_url=self._token_url,
            grant_type=grant_type,
        )
        ssl_verify = temporal_config.ssl_verify

        data: dict[str, str] = {
            "grant_type": grant_type,
            "client_id": self._temporal_client_id,
            "client_secret": self._temporal_client_secret,
        }
        if grant_type == "password":
            data["username"] = self._temporal_username
            data["password"] = self._temporal_password
            data["scope"] = self._scope

        async with httpx.AsyncClient(timeout=15, verify=ssl_verify) as client:
            resp = await client.post(self._token_url, data=data)
            resp.raise_for_status()
            token_data = resp.json()

        self._temporal_token = token_data["access_token"]
        self._temporal_expires_at = time.time() + token_data.get("expires_in", 300)
        logger.info(
            "temporal_token_acquired",
            grant_type=grant_type,
            expires_in=token_data.get("expires_in", 300),
        )
