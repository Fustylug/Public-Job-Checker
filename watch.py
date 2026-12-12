"""Watches an Amazon hiring search page and sends a phone alert (via ntfy) for new listings."""
import json
import os
import re
import sys
import traceback
import urllib.request
from pathlib import Path

URL = os.environ.get("SEARCH_URL", "")
TOPIC = os.environ.get("NTFY_TOPIC", "")
TEST = os.environ.get("TEST", "").lower() == "true"
STATE = Path("seen.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# Collects every link on the page that points at a job detail page.
JS = r"""() => {
  const out = {};
  document.querySelectorAll('a[href]').forEach(a => {
    if (/jobDetail|jobId=/i.test(a.href)) {
      out[a.href] = (a.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 100);
    }
  });
  return out;
}"""


def notify(title, body, click=None, priority="high"):
    headers = {"Title": title, "Priority": priority}
    if click:
        headers["Click"] = click
    req = urllib.request.Request(
        f"https://ntfy.sh/{TOPIC}", data=body.encode("utf-8"),
        headers=headers, method="POST")
    urllib.request.urlopen(req, timeout=20).read()


def scrape():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 1600}, user_agent=UA)
        page.goto(URL, wait_until="domcontentloaded", timeout=60_000)
        try:
            page.wait_for_selector("a[href*='jobDetail'], a[href*='jobId=']", timeout=20_000)
        except Exception:
            pass  # no listings may simply mean nothing is posted right now
        for _ in range(6):  # scroll so lazy-loaded cards appear
            page.mouse.wheel(0, 2500)
            page.wait_for_timeout(700)
        if TEST:
            page.screenshot(path="debug.png", full_page=True)
            Path("debug.html").write_text(page.content(), encoding="utf-8")
        found = page.evaluate(JS)
        browser.close()

    jobs = {}
    for href, text in found.items():
        m = re.search(r"JOB-[A-Z]{2}-\d+", href)  # stable ID if the URL has one
        jobs[m.group(0) if m else href] = {"title": text, "url": href}
    return jobs


def main():
    if not URL or not TOPIC:
        sys.exit("Set the SEARCH_URL and NTFY_TOPIC secrets first.")

    try:
        jobs = scrape()
    except Exception:
        traceback.print_exc()
        if TEST:
            raise
        return  # a failed scheduled run is skipped quietly; the next run tries again

    first_run = not STATE.exists()
    seen = {} if first_run else json.loads(STATE.read_text())
    new_ids = [i for i in jobs if i not in seen]
    print(f"{len(jobs)} listings on page, {len(new_ids)} not seen before")

    if TEST:
        sample = "; ".join(j["title"][:50] for j in list(jobs.values())[:3]) or "none"
        notify("Amazon watch test", f"Found {len(jobs)} listing links. Sample: {sample}",
               priority="default")
    elif first_run:
        notify("Amazon watch is live",
               f"Baseline saved with {len(jobs)} current listings. New ones will alert you.",
               priority="default")
    elif new_ids:
        lines = [jobs[i]["title"] or i for i in new_ids[:5]]
        notify(f"{len(new_ids)} new Amazon job(s)", "\n".join(lines),
               click=jobs[new_ids[0]]["url"])

    # Remember everything ever seen so a half-loaded page can't cause repeat alerts.
    merged = {**seen, **{i: j["title"] for i, j in jobs.items()}}
    merged = dict(list(merged.items())[-1000:])
    if first_run or set(merged) != set(seen):
        STATE.write_text(json.dumps(merged, indent=1))


if __name__ == "__main__":
    main()
