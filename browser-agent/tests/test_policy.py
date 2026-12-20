"""安全策略单测：SSRF、域名白名单、写操作审批。"""

from __future__ import annotations

import pytest

from browser_agent.policy import ActionBlocked, Policy


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/admin",
    "http://localhost:8765/",
    "http://10.0.0.8/",
    "http://172.16.5.4/",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data",
    "file:///etc/passwd",
    "ftp://example.com/a",
])
def test_unsafe_urls_blocked(url):
    ok, _ = Policy().check_url(url)
    assert ok is False
    with pytest.raises(ActionBlocked):
        Policy().assert_url(url)


def test_public_domain_and_allowlist():
    p = Policy(allowed_domains=("example.com",))
    assert p.check_url("https://notice.example.com/a")[0] is True
    assert p.check_url("https://example.com/a")[0] is True
    ok, why = p.check_url("https://evil.com/a")
    assert ok is False and "白名单" in why


def test_write_actions_require_approval():
    p = Policy()
    assert p.check_action("open")[0] is True
    assert p.check_action("click")[0] is True
    assert p.check_action("submit")[0] is False
    assert p.check_action("submit", approved=True)[0] is True
    ok, why = p.check_action("trade")
    assert ok is False and "审批" in why
    with pytest.raises(ActionBlocked):
        p.assert_action("pay")


def test_unknown_action_rejected():
    ok, why = Policy().check_action("eval_js")
    assert ok is False and "未知动作" in why
