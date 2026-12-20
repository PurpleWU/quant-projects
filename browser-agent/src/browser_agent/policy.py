"""安全策略：URL 白名单 / SSRF 拦截 / 写操作审批分级。

【为什么存在】浏览器智能体能访问外部页面并点击，风险最高的是“被诱导访问内网”
  与“在外部站点执行提交/交易等写操作”。这里用确定性规则在动作执行前拦截：
    - 仅允许 http/https；
    - 默认拒绝 localhost、内网/保留地址（127/8、10/8、172.16/12、192.168/16、169.254/16 等）；
    - 配置 allowed_domains 后，只允许命中域名（含子域名）的页面；
    - 写操作（提交表单/发布/删除/交易/支付/登录）默认拒绝，需显式审批；
      只读动作（打开、读取、点击导航、输入查询词）直接允许。
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass, field
from typing import Iterable
from urllib.parse import urlparse

READ_ONLY_ACTIONS = frozenset({
    "open", "read_page", "screenshot", "extract_table", "scroll",
    "click", "type", "select", "download", "read",
})
WRITE_ACTIONS = frozenset({
    "submit", "post", "publish", "delete", "remove", "trade", "order",
    "pay", "payment", "transfer", "login", "signup", "register", "update",
})


class ActionBlocked(PermissionError):
    """动作被策略拦截（URL 不安全、域名不在白名单、写操作未审批等）。"""


@dataclass
class Policy:
    """动作策略；`allowed_domains` 为空表示允许所有公网域名。"""

    allowed_domains: tuple[str, ...] = ()
    allow_private_networks: bool = False
    approved_writes: set[str] = field(default_factory=set)
    resolve_dns: bool = False  # 线上可开启 DNS 解析防域名指向内网；默认关闭避免测试联网

    def __post_init__(self) -> None:
        self.allowed_domains = tuple(
            d.lower().strip().lstrip(".") for d in self.allowed_domains if d and d.strip()
        )

    # ------------------------------------------------------------ URL 校验
    def check_url(self, url: str) -> tuple[bool, str]:
        """校验 URL 是否允许访问，返回 (是否允许, 原因)。"""
        try:
            parsed = urlparse((url or "").strip())
        except ValueError:
            return False, "URL 解析失败"
        if parsed.scheme not in ("http", "https"):
            return False, f"仅允许 http/https，收到 {parsed.scheme or '空'}"
        host = (parsed.hostname or "").lower().strip(".")
        if not host:
            return False, "URL 缺少主机名"
        if host in ("localhost", "localhost.localdomain") or host.endswith(".localhost"):
            if not self.allow_private_networks:
                return False, "localhost 不在允许范围"
        if not self.allow_private_networks and self._is_private_host(host):
            return False, f"拒绝访问内网/保留地址：{host}"
        if self.allowed_domains:
            if not any(host == d or host.endswith("." + d) for d in self.allowed_domains):
                return False, f"域名不在白名单：{host}"
        return True, ""

    def _is_private_host(self, host: str) -> bool:
        ip = self._parse_ip(host)
        if ip is None and self.resolve_dns:
            try:
                ip = ipaddress.ip_address(socket.gethostbyname(host))
            except (OSError, ValueError):
                ip = None
        if ip is None:
            return False
        return (
            ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
            or ip.is_multicast or ip.is_unspecified
        )

    @staticmethod
    def _parse_ip(host: str):
        try:
            return ipaddress.ip_address(host)
        except ValueError:
            return None

    def assert_url(self, url: str) -> None:
        ok, why = self.check_url(url)
        if not ok:
            raise ActionBlocked(why)

    # ------------------------------------------------------------ 动作校验
    def check_action(self, action: str, *, approved: bool = False) -> tuple[bool, str]:
        """校验动作类型；写操作需要显式审批。"""
        name = (action or "").lower()
        if name in READ_ONLY_ACTIONS:
            return True, ""
        if name in WRITE_ACTIONS:
            if approved or name in self.approved_writes:
                return True, ""
            return False, f"写操作需要人工审批：{name}"
        return False, f"未知动作类型：{action}"

    def assert_action(self, action: str, *, approved: bool = False) -> None:
        ok, why = self.check_action(action, approved=approved)
        if not ok:
            raise ActionBlocked(why)

    def allow_domains(self, domains: Iterable[str]) -> "Policy":
        """返回带域名白名单的新策略（不修改原对象，便于并发任务隔离）。"""
        return Policy(
            allowed_domains=tuple(domains),
            allow_private_networks=self.allow_private_networks,
            approved_writes=set(self.approved_writes),
            resolve_dns=self.resolve_dns,
        )

    def with_approvals(self, actions: Iterable[str]) -> "Policy":
        """返回带人工审批通过动作集合的新策略（只允许明确列出的写动作）。"""
        return Policy(
            allowed_domains=self.allowed_domains,
            allow_private_networks=self.allow_private_networks,
            approved_writes=set(self.approved_writes) | {str(a).lower() for a in actions if a},
            resolve_dns=self.resolve_dns,
        )
