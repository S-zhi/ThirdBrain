"""使用真实演示服务与 Chromium 检查检索、复制和响应式布局。"""

import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
from playwright.sync_api import Page, Route, expect, sync_playwright


@contextmanager
def demo_service() -> Iterator[tuple[str, str]]:
    """支持已启动的演示，也可在空闲端口启动独立的临时演示。"""
    if os.getenv("DEMO_PORT"):
        yield f"http://127.0.0.1:{int(os.environ['DEMO_PORT'])}", os.environ["KNOWLEDGE_API_KEY"]
        return

    key = secrets.token_urlsafe(24)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    with subprocess.Popen(
        [sys.executable, "-m", "src.cli.demo", "--port", str(port)],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "KNOWLEDGE_API_KEY": key},
    ) as server:
        try:
            with httpx.Client(trust_env=False, timeout=1) as client:
                for _ in range(150):
                    if server.poll() is not None:
                        raise RuntimeError("演示进程意外退出")
                    try:
                        if client.get(f"{origin}/health").json().get("mode") == "demo":
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.2)
                else:
                    raise TimeoutError("演示服务未就绪")
            yield origin, key
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()


def check_layout(page: Page) -> None:
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.evaluate("""() => {
        const boxes = Array.from(document.querySelectorAll(
          'textarea, .fields input, select, button, summary, .modes span'
        ), node => node.getBoundingClientRect()).filter(box => box.width > 0);
        return boxes.every((a, i) => a.left >= 0 && a.right <= innerWidth &&
          boxes.slice(i + 1).every(b => a.right <= b.left || b.right <= a.left ||
                                      a.bottom <= b.top || b.bottom <= a.top));
    }""")


def exercise(page: Page, origin: str, key: str) -> None:
    page.goto(f"{origin}/web/?q=CreateTensor")
    expect(page.locator("#health")).to_have_text("离线演示")
    assert page.input_value("#question") == "CreateTensor"
    assert page.input_value("#version") == "v1"
    check_layout(page)
    page.click("#askButton")
    expect(page.locator("#queryStatus")).to_contain_text("密钥")
    check_layout(page)
    page.fill("#serviceKey", key)
    page.select_option("#topK", "1")

    def inspect_loading(route: Route) -> None:
        assert page.is_visible("#loadingView") and page.is_disabled("#askButton")
        check_layout(page)
        route.continue_()

    page.route("**/api/v1/retrieval/query", inspect_loading, times=1)
    with page.expect_response("**/api/v1/retrieval/query") as pending:
        page.click("#askButton")
    payload = pending.value.request.post_data_json
    assert isinstance(payload, dict)
    assert pending.value.ok and payload["top_k"] == 1 and payload["update_wiki"] is False
    assert payload["namespace"] == "org.example.tensor.v1" and payload["version"] == "v1"
    expect(page.locator("#resultState")).to_have_text("1 条结果")
    assert page.inner_text("#latency").removesuffix(" ms").isdigit()
    detail = page.locator(".detail")
    expect(detail).to_contain_text("CreateTensor(Desc *desc)")
    expect(detail).to_contain_text("非空张量描述符")
    expect(detail).to_contain_text("新建的张量指针")
    expect(detail).to_contain_text("CreateTensor(&desc)")
    check_layout(page)
    page.click("summary")
    expect(detail).to_be_hidden()
    page.click("summary")
    page.click(".tools button")
    expect(page.locator(".tools button")).to_have_text("已复制")
    assert "CreateTensor(Desc *desc)" in page.evaluate("navigator.clipboard.readText()")
    page.click("#resetButton")
    assert not page.input_value("#question")
    page.fill("#question", "CreateTensor")
    page.fill("#version", "v2")
    page.press("#question", "Control+Enter")
    expect(page.locator("#resultState")).to_have_text("0 条结果")
    expect(page.locator(".empty")).to_be_visible()
    check_layout(page)

    page.fill("#version", "v1")
    page.click("text=精确名称")
    with page.expect_response("**/api/v1/agent/query/once") as pending:
        page.click("#askButton")
    exact = pending.value.request.post_data_json
    assert isinstance(exact, dict)
    assert pending.value.ok and exact["top_k"] == 1 and exact["query_type"] == "name"
    assert exact["filters"] == {"namespace": "org.example.tensor.v1", "version": "v1"}
    expect(detail).to_contain_text("Tensor *CreateTensor(Desc *desc)")
    check_layout(page)
    page.click(".raw summary")
    expect(page.locator(".raw pre")).to_contain_text("Tensor *")
    check_layout(page)
    page.fill("#namespace", "org.other.tensor.v1")
    page.click("#askButton")
    expect(page.locator(".empty")).to_be_visible()
    check_layout(page)


def main() -> None:
    chrome = os.getenv("CHROME_BIN") or shutil.which("google-chrome") or shutil.which("chromium")
    with demo_service() as (origin, key), sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome)
        errors: list[str] = []
        for width in (1440, 390):
            page = browser.new_page(viewport={"width": width, "height": 880})
            page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            page.set_default_timeout(10000)
            exercise(page, origin, key)
            page.close()
            assert not errors, errors
            print(f"PASS {width}px · 0 console/page errors · no overflow or overlap")
        browser.close()


if __name__ == "__main__":
    main()
