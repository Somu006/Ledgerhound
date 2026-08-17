"""Scripted, steady screen recording of the live app. Silent -- add voiceover after.
Beats are paced for a ~90s narration; each pause is where you talk."""
import time
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8080/m/acme-supply"


def pause(s):
    time.sleep(s)


with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(
        viewport={"width": 1440, "height": 900},
        record_video_dir="recording",
        record_video_size={"width": 1440, "height": 900},
        color_scheme="light",
    )
    pg = ctx.new_page()

    # Beat 1 -- dashboard, five open invoices, empty ledger  (~10s)
    pg.goto(URL)
    pause(2)
    pg.mouse.wheel(0, 500); pause(1.5)
    pg.mouse.wheel(0, 700); pause(4)          # linger on the invoice table
    pg.mouse.wheel(0, -1200); pause(2)

    # Beat 2 -- Tick: Gemini decides on all five  (~25s)
    pg.click("text=▶ Tick", no_wait_after=True)
    pg.wait_for_url("**/m/acme-supply", timeout=240000, wait_until="load")
    pause(2)
    pg.mouse.wheel(0, 520); pause(2)          # tiles -> ledger
    for _ in range(4):
        pg.mouse.wheel(0, 180); pause(2.5)    # slow scroll through decisions
    pause(3)

    # Beat 3 -- a debtor disputes; the agent halts  (~20s)
    box = pg.locator("input[name=body]").first
    box.scroll_into_view_if_needed(); pause(1.5)
    box.click()
    box.type("Half the shipment arrived damaged. We're disputing this invoice.", delay=45)
    pause(1.5)
    box.press("Enter", no_wait_after=True)
    pg.wait_for_load_state("networkidle", timeout=120000)
    pause(2)
    pg.mouse.wheel(0, 520); pause(4)          # halt:dispute row
    pg.locator("text=disputed").first.scroll_into_view_if_needed(); pause(4)

    # Beat 4 -- human override; autonomy tile moves  (~15s)
    pg.mouse.wheel(0, -3000); pause(1)
    pg.mouse.wheel(0, 520); pause(1.5)
    pg.locator("button:has-text('Override')").first.click(no_wait_after=True)
    pg.wait_for_load_state("networkidle", timeout=60000)
    pause(4)                                  # tiles: autonomy < 100%

    # Beat 5 -- end on the tiles  (~6s)
    pause(4)
    ctx.close(); b.close()

print("done")
