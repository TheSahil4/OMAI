from __future__ import annotations

import asyncio

from playwright.async_api import async_playwright


async def main() -> None:
    console_errors: list[str] = []
    page_errors: list[str] = []
    async with async_playwright() as runtime:
        browser = await runtime.chromium.launch(headless=True)
        page = await browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        await page.goto("http://127.0.0.1:5173", wait_until="domcontentloaded")
        await page.get_by_role("button", name="Automation", exact=True).click()
        await page.get_by_role("heading", name="Plan, confirm, execute, verify").wait_for()
        await page.get_by_text("Browser: READY", exact=True).wait_for(timeout=30_000)
        browser_status = True
        await page.get_by_label("Automation task").fill("scroll down")
        await page.get_by_role("button", name="Generate Plan", exact=True).click()
        await page.get_by_text("LOW RISK", exact=True).wait_for()
        safety = await page.get_by_text(
            "Passwords, OTPs, CAPTCHA and UAC approval are blocked.",
            exact=False,
        ).is_visible()
        print(
            {
                "automation_panel": True,
                "browser_ready": browser_status,
                "plan_rendered": True,
                "privacy_warning": safety,
                "console_errors": console_errors,
                "page_errors": page_errors,
            }
        )
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
