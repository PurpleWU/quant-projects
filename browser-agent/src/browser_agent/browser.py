"""浏览器执行层：Playwright（懒加载）与离线 FakeBrowser。

【功能】只暴露只读优先的页面操作：open / read_page / click / type_text /
  select / scroll / screenshot / extract_table / download。
【为什么有 FakeBrowser】服务器与 CI 不适合每次测试都起 Chromium；FakeBrowser 用脚本化
  页面完成死循环检测、跨平台冲突、提示词注入等回测，真实执行层保持薄封装。
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


@dataclass
class PageContent:
    """页面快照：文本、标题、URL、内容哈希（用于检测“点了没变化”）。"""

    url: str
    text: str
    title: str = ""
    screenshot: str = ""
    table: list[list[str]] = field(default_factory=list)

    @property
    def content_hash(self) -> str:
        raw = f"{self.url}|{self.title}|{self.text}|{self.table}".encode("utf-8", errors="ignore")
        return hashlib.sha1(raw).hexdigest()


class Browser(Protocol):
    """执行层接口（PlaywrightBrowser 与 FakeBrowser 都实现它）。"""

    def open(self, url: str) -> PageContent: ...
    def read_page(self) -> PageContent: ...
    def click(self, selector: str) -> PageContent: ...
    def type_text(self, selector: str, text: str) -> None: ...
    def select(self, selector: str, value: str) -> None: ...
    def scroll(self, pages: int = 1) -> None: ...
    def screenshot(self, path: str) -> str: ...
    def extract_table(self, selector: str = "") -> list[list[str]]: ...
    def download(self, selector: str, path: str) -> str: ...
    def submit(self, selector: str) -> None: ...
    def close(self) -> None: ...


class BrowserError(RuntimeError):
    """浏览器操作失败（页面打不开、选择器超时等）。"""


class FakeBrowser:
    """离线脚本化浏览器：页面、点击跳转、失败注入都可在构造时配置。

    pages: {url: {"text": ..., "title": ..., "table": [...], "screenshot": ...,
                  "links": {selector: next_url}, "actions": {selector: {"text": ...}}}}
    fail_times: {url: 失败次数}，用于测试重试与退避
    """

    def __init__(self, pages: dict[str, dict[str, Any]] | None = None,
                 fail_times: dict[str, int] | None = None,
                 clock: Callable[[], float] | None = None):
        self.pages = dict(pages or {})
        self.fail_times = dict(fail_times or {})
        self.current_url = ""
        self._current: PageContent | None = None
        self.history: list[str] = []
        self.actions: list[tuple[str, str]] = []
        self.downloads: list[str] = []
        self._clock = clock or time.monotonic

    def open(self, url: str) -> PageContent:
        self.history.append(url)
        self.actions.append(("open", url))
        if self.fail_times.get(url, 0) > 0:
            self.fail_times[url] -= 1
            raise BrowserError(f"页面加载失败：{url}")
        page = self.pages.get(url)
        if page is None:
            raise BrowserError(f"页面不存在：{url}")
        self.current_url = url
        self._current = self._build(url, page)
        return self._current

    def read_page(self) -> PageContent:
        self.actions.append(("read_page", self.current_url))
        if self._current is None:
            raise BrowserError("尚未打开页面")
        return self._current

    def click(self, selector: str) -> PageContent:
        self.actions.append(("click", selector))
        page = self.pages.get(self.current_url) or {}
        links = page.get("links") or {}
        target = links.get(selector)
        if target:
            return self.open(target)
        if self._current is not None:
            # 点击后页面无变化：返回原页面（由循环层判定哈希不变）
            return self._current
        raise BrowserError(f"未找到可点击元素：{selector}")

    def type_text(self, selector: str, text: str) -> None:
        self.actions.append(("type", f"{selector}={text}"))

    def select(self, selector: str, value: str) -> None:
        self.actions.append(("select", f"{selector}={value}"))

    def scroll(self, pages: int = 1) -> None:
        self.actions.append(("scroll", str(pages)))

    def screenshot(self, path: str) -> str:
        self.actions.append(("screenshot", path))
        if self._current is not None:
            self._current.screenshot = path
        return path

    def extract_table(self, selector: str = "") -> list[list[str]]:
        self.actions.append(("extract_table", selector))
        return list(self._current.table) if self._current is not None else []

    def download(self, selector: str, path: str) -> str:
        self.actions.append(("download", selector))
        self.downloads.append(path)
        return path

    def submit(self, selector: str) -> None:
        """写操作：仅在策略明确审批后才会被 dispatch 调用。"""
        self.actions.append(("submit", selector))

    def close(self) -> None:
        self.actions.append(("close", ""))

    def _build(self, url: str, page: dict[str, Any]) -> PageContent:
        return PageContent(
            url=url,
            text=str(page.get("text") or ""),
            title=str(page.get("title") or ""),
            screenshot=str(page.get("screenshot") or ""),
            table=[list(row) for row in page.get("table") or []],
        )


class PlaywrightBrowser:
    """真实执行层：懒导入 playwright，按需启动无头 Chromium。

    【资源约束】2C2GB 服务器请限制单实例/单页面，并用 Docker 限制内存；每次任务
    使用独立 BrowserContext，close() 时统一释放。
    """

    def __init__(self, *, headless: bool = True, timeout_ms: int = 15000,
                 user_agent: str = ""):
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.user_agent = user_agent
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._last_download = ""

    def _ensure(self):
        if self._page is not None:
            return self._page
        try:
            from playwright.sync_api import sync_playwright  # 懒加载
        except ImportError as exc:  # pragma: no cover - 真实环境才触发
            raise BrowserError("未安装 playwright：pip install 'browser-agent[browser]'") from exc
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless)
        self._context = self._browser.new_context(
            user_agent=self.user_agent or None, accept_downloads=True
        )
        self._page = self._context.new_page()
        self._page.set_default_timeout(self.timeout_ms)
        return self._page

    def open(self, url: str) -> PageContent:
        page = self._ensure()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            page.wait_for_timeout(300)
        except Exception as exc:  # noqa: BLE001 统一转 BrowserError
            raise BrowserError(f"页面加载失败：{type(exc).__name__}") from exc
        return self.read_page()

    def read_page(self) -> PageContent:
        page = self._ensure()
        title = page.title()
        text = page.inner_text("body")
        table = self.extract_table("table")
        return PageContent(url=page.url, text=text, title=title, table=table)

    def click(self, selector: str) -> PageContent:
        page = self._ensure()
        page.click(selector)
        page.wait_for_timeout(300)
        return self.read_page()

    def type_text(self, selector: str, text: str) -> None:
        page = self._ensure()
        page.fill(selector, text)

    def select(self, selector: str, value: str) -> None:
        page = self._ensure()
        page.select_option(selector, value)

    def scroll(self, pages: int = 1) -> None:
        page = self._ensure()
        for _ in range(max(1, int(pages))):
            page.mouse.wheel(0, 1200)
            page.wait_for_timeout(200)

    def screenshot(self, path: str) -> str:
        page = self._ensure()
        page.screenshot(path=path, full_page=False)
        return path

    def extract_table(self, selector: str = "") -> list[list[str]]:
        page = self._ensure()
        rows: list[list[str]] = []
        try:
            loc = page.locator(selector or "table")
            for i in range(min(loc.count(), 10)):
                tbl = loc.nth(i)
                for tr in tbl.locator("tr").all()[:100]:
                    cells = [c.inner_text().strip() for c in tr.locator("th,td").all()]
                    if cells:
                        rows.append(cells)
        except Exception:  # noqa: BLE001 无表格时返回空
            return rows
        return rows

    def download(self, selector: str, path: str) -> str:
        page = self._ensure()
        with page.expect_download(timeout=self.timeout_ms) as dl:
            page.click(selector)
        dl.value.save_as(path)
        return path

    def submit(self, selector: str) -> None:
        page = self._ensure()
        page.click(selector)
        page.wait_for_timeout(300)

    def close(self) -> None:
        for obj in (self._context, self._browser):
            try:
                if obj is not None:
                    obj.close()
            except Exception:  # noqa: BLE001 清理阶段不抛错
                pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:  # noqa: BLE001
            pass
        self._page = self._context = self._browser = self._pw = None
