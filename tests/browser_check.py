"""Exercise the Streamlit UI in Chromium and save browser evidence."""
# Automates Streamlit UI testing using Playwright and Chromium,
# validates shopping interactions, checks mobile responsiveness,
# and captures screenshots as browser test evidence.

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def turn(page, message: str, expected: str) -> None:
    chat = page.get_by_placeholder("Describe what you need or type help")
    chat.fill(message)
    chat.press("Enter")
    expect(page.get_by_text(expected, exact=False).last).to_be_visible()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:3000")
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path, default=Path("evidence"))
    args = parser.parse_args()
    shots = args.output / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)
    lines = [datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat(timespec="seconds")]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chromium)
        lines.append(f"Chromium {browser.version}, Streamlit page {args.url}")
        page = browser.new_page(viewport={"width": 1440, "height": 1050}, device_scale_factor=1)
        expect.set_options(timeout=70000)
        page.goto(args.url, wait_until="domcontentloaded")
        expect(page.get_by_role("heading", name="Shopping Advisor")).to_be_visible(timeout=20000)
        expect(page.get_by_role("button", name="Headphones under 5,000 rupees")).to_be_visible()
        page.screenshot(path=shots / "01-home.png", animations="disabled")
        lines.append("PASS browser startup and interactive examples")

        turn(page, "Aster noise cancelling headphones under 5,000 rupees", "No catalogue matches")
        expect(page.get_by_text("Under 5,000 rupees", exact=True)).to_be_visible()
        page.screenshot(path=shots / "02-no-match.png", animations="disabled")
        lines.append("PASS strict budget yields no match and sidebar saves cap")

        turn(page, "up to 5,000 rupees", "Aster Hush")
        expect(page.get_by_text("HP05", exact=True)).to_be_visible()
        expect(page.get_by_text("Up to 5,000 rupees", exact=True)).to_be_visible()
        expect(page.get_by_role("listitem").filter(has_text="Aster Hush")).to_contain_text("5,000 rupees")
        expect(page.get_by_text("Aster", exact=True)).to_be_visible()
        page.screenshot(path=shots / "03-memory-and-result.png", animations="disabled")
        lines.append("PASS follow-up changes cap while reusing Aster and noise cancelling")
        page.get_by_text("Show run details", exact=True).click()
        page.get_by_text("Run details for turn 2", exact=True).click()
        trace = page.get_by_test_id("stJson").last
        expect(trace).to_be_visible()
        expect(trace.get_by_text('"filter_catalogue"', exact=False)).to_be_visible()
        expect(trace.get_by_text('"HP05"', exact=False)).to_be_visible()
        expect(trace.get_by_text('"request_id"', exact=True)).to_be_visible()
        expect(trace.get_by_text('"completion_tokens"', exact=True)).to_be_visible()
        trace.screenshot(path=shots / "04-tool-trace.png", animations="disabled")
        lines.append("PASS turn 2 shows catalogue SKU, model request ID and token usage")

        turn(page, "change budget to -4000", "whole rupees")
        expect(page.get_by_text("Up to 5,000 rupees", exact=True)).to_be_visible()
        page.screenshot(path=shots / "05-invalid-budget.png", animations="disabled")
        lines.append("PASS invalid budget keeps stored cap")
        page.get_by_role("button", name="Start over").click()
        expect(page.get_by_text("Requirements cleared.", exact=False)).to_be_visible()
        expect(page.get_by_text("Any budget", exact=True)).to_be_visible()
        lines.append("PASS Start over clears browser session requirements")

        fresh = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=1,
                                 is_mobile=True, has_touch=True)
        fresh.goto(args.url, wait_until="domcontentloaded")
        expect(fresh.get_by_role("heading", name="Shopping Advisor")).to_be_visible(timeout=20000)
        expect(fresh.get_by_placeholder("Describe what you need or type help")).to_be_visible()
        width = fresh.evaluate(
            "() => [document.documentElement.clientWidth, document.documentElement.scrollWidth]"
        )
        assert width[1] <= width[0] + 1, f"Unexpected horizontal overflow: {width}"
        fresh.screenshot(path=shots / "06-mobile.png", animations="disabled")
        lines.append("PASS mobile entry point, composer and horizontal fit")

        inventory = browser.new_page(viewport={"width": 1440, "height": 1150}, device_scale_factor=1)
        inventory.goto(args.url, wait_until="domcontentloaded")
        expect(inventory.get_by_role("heading", name="Shopping Advisor")).to_be_visible(timeout=20000)
        turn(inventory, "what all monitors you have", "Showing 8 by ascending price.")
        for index in range(1, 9):
            expect(inventory.get_by_text(f"MN{index:02}", exact=True)).to_be_visible()
        expect(inventory.get_by_role("listitem").filter(has_text="rupees")).to_have_count(8)
        inventory.screenshot(path=shots / "07-monitor-catalogue.png", animations="disabled")
        lines.append("PASS exact monitor inventory question shows all 8 catalogue entries")
        browser.close()
    (args.output / "browser_checks.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
