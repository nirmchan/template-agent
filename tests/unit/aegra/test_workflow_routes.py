"""Unit tests for deep_agent/aegra/workflow_routes.py — helpers (RBAC is covered in tests/unit/temporal/test_workflow_routes_auth.py)."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi import HTTPException

from deep_agent.aegra.workflow_routes import (
    _check_temporal,
    _validate_name,
)


class TestCheckTemporal:
    def test_raises_503_when_disabled(self):
        with (
            patch("deep_agent.aegra.workflow_routes.temporal_config") as mock_cfg,
            pytest.raises(HTTPException) as exc,
        ):
            mock_cfg.enabled = False
            _check_temporal()
        assert exc.value.status_code == 503

    def test_passes_when_enabled(self):
        with patch("deep_agent.aegra.workflow_routes.temporal_config") as mock_cfg:
            mock_cfg.enabled = True
            _check_temporal()


class TestValidateName:
    def test_valid_names(self):
        for name in ["my-workflow", "test_123", "ABC"]:
            _validate_name(name)

    def test_invalid_names(self):
        for name in ["has space", "has/slash", "has.dot", "has@at", ""]:
            with pytest.raises(HTTPException) as exc:
                _validate_name(name)
            assert exc.value.status_code == 400
