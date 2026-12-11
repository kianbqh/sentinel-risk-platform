import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "infra" / "template.yaml"


@pytest.mark.skipif(shutil.which("cfn-lint") is None, reason="cfn-lint not installed")
def test_template_lints_clean():
    r = subprocess.run(["cfn-lint", str(TEMPLATE)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_template_has_required_resources():
    text = TEMPLATE.read_text()
    for needle in ["PackageType: Image", "AWS::Serverless::HttpApi", "AWS::DynamoDB::Table", "AWS::S3::Bucket",
                   "AWS::CloudWatch::Alarm", "ExtendedStatistic: p99", "RetentionInDays: 7"]:
        assert needle in text, needle
