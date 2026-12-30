"""用 Chromium 验证本机演示页的桌面、手机布局和范围过滤。"""

import os

from playwright.sync_api import sync_playwright


def main() -> None:
    port = int(os.getenv("DEMO_PORT", "8000"))
    key = os.environ["KNOWLEDGE_API_KEY"]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROME_BIN"))
        errors: list[str] = []
        for width in (1440, 390):
            page = browser.new_page(viewport={"width": width, "height": 880})
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.set_default_timeout(10000)
            page.goto(f"http://127.0.0.1:{port}/web/?q=CreateTensor")
            page.wait_for_function("document.getElementById('version').value === 'v1'")
            assert page.input_value("#question") == "CreateTensor"
            page.fill("#serviceKey", key)
            page.click("#askButton")
            page.wait_for_selector("#resultTitle:visible")
            assert "CreateTensor(Desc *desc)" in page.inner_text("#resultContent")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.click("#resetButton")
            page.fill("#question", "CreateTensor")
            page.click("summary")
            page.fill("#version", "v2")
            page.click("#askButton")
            page.wait_for_selector("#resultTitle:visible")
            assert "NOT ENOUGH" in page.inner_text("#resultState")
            assert not errors, errors
            page.close()
            print(f"PASS {width}px")
        browser.close()


if __name__ == "__main__":
    main()
