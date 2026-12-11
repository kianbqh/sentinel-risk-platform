import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "model"))
sys.path.insert(0, str(ROOT / "local"))


@pytest.fixture
def aws_env(monkeypatch):
    """moto-mocked S3 + DynamoDB with the same resources as the SAM template."""
    from moto import mock_aws

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    with mock_aws():
        from bootstrap import bootstrap

        names = bootstrap(None)
        for k, v in names.items():
            monkeypatch.setenv(k, v)
        import handler

        handler._state.clear()
        handler._state.update({"model": None, "cold": True})
        yield names
