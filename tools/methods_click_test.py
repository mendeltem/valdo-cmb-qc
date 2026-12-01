"""Headless click test of methods.html (chromium via Playwright). usage: python tools/methods_click_test.py BASE_URL OUT_DIR"""
import json, os, sys, glob
from playwright.sync_api import sync_playwright

BASE, OUT = sys.argv[1].rstrip("/"), sys.argv[2]
os.makedirs(OUT, exist_ok=True)
exe = glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-1255/chrome-linux*/chrome"))[0]
errs, cons, bad = [], [], []
stats = dict(bars=0, points_lesion=0, points_case=0, rows=0, views=0, view_imgs_ok=0, ov_toggles=0, filters=0, method_switch=0, opened=[])

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=exe)
    pg = b.new_page(viewport={"width": 1400, "height": 1000})
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: cons.append(m.text) if m.type == "error" else None)
    pg.on("response", lambda r: bad.append(f"{r.status} {r.url}") if r.status >= 400 else None)
    pg.on("requestfailed", lambda r: bad.append(f"failed {r.url}"))
    pg.goto(BASE + "/index.html", wait_until="networkidle")
    pg.click("a[href='methods.html']"); pg.wait_for_load_state("networkidle")
    assert pg.url.endswith("methods.html"), pg.url
    pg.screenshot(path=f"{OUT}/01_top.png", full_page=False)
    pg.locator("#bars").screenshot(path=f"{OUT}/02_bars.png")
    pg.locator("#dice").screenshot(path=f"{OUT}/03_dice_lesion.png")

    def imgs_ok():
        return pg.evaluate("""() => [...document.querySelectorAll('#vbox img')].filter(i => i.style.display !== 'none').every(i => i.complete && i.naturalWidth === 384 && i.naturalHeight === 2688)""")

    def open_rows(n, tag):
        rows = pg.locator("#tbody tr"); k = rows.count()
        for i in range(min(n, k)):
            rows.nth(i).click(); pg.wait_for_function("() => [...document.querySelectorAll('#vbox img')].every(i => i.complete)")
            stats["rows"] += 1; stats["views"] += 1
            if imgs_ok(): stats["view_imgs_ok"] += 1
            stats["opened"].append(tag + ":" + pg.locator("#tbody tr.cur").get_attribute("data-id"))

    # every bar of every method panel
    nb = pg.locator("#bars .hit").count()
    for i in range(nb):
        g = pg.locator("#bars .hit").nth(i); sel = json.loads(g.get_attribute("data-sel"))
        g.evaluate("e => e.scrollIntoView({block: 'center'})"); bb = g.locator("rect.m").bounding_box()
        pg.wait_for_timeout(150); bb = g.locator("rect.m").bounding_box(); pg.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
        if not pg.locator("#tip").is_visible(): print("NO TIP bar", i, bb, pg.evaluate("([x,y]) => {const e=document.elementFromPoint(x,y); return e.outerHTML.slice(0,300)}", [bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2])); raise SystemExit(2)
        g.click(); stats["bars"] += 1
        pg.wait_for_function("() => [...document.querySelectorAll('#vbox img')].every(i => i.complete)")
        if imgs_ok(): stats["view_imgs_ok"] += 1
        stats["views"] += 1; stats["opened"].append(f"bar {sel['meth']} {sel['cls']} {sel['v']}:" + pg.locator("#tbody tr.cur").get_attribute("data-id"))
        if i % 3 == 0: open_rows(2, f"rows {sel['meth']} {sel['cls']} {sel['v']}")
    # viewer interactions
    pg.locator("#tbody tr").first.click()
    pg.locator("#vbox").screenshot(path=f"{OUT}/04_viewer_overlay_on.png")
    for k in range(3):
        btns = pg.locator("#vmeth button"); btns.nth(k).click(); stats["method_switch"] += 1
        pg.wait_for_function("() => [...document.querySelectorAll('#vbox img')].every(i => i.complete)")
        if imgs_ok(): stats["view_imgs_ok"] += 1
    pg.keyboard.press("o"); stats["ov_toggles"] += 1
    assert pg.locator("#vo").is_hidden()
    pg.locator("#vbox").screenshot(path=f"{OUT}/05_viewer_overlay_off.png")
    pg.click("#ovb"); stats["ov_toggles"] += 1; assert pg.locator("#vo").is_visible()
    pg.click("#up"); pg.click("#dn"); pg.keyboard.press("ArrowDown"); pg.keyboard.press("ArrowUp")
    pg.mouse.move(*[v + 50 for v in (pg.locator("#vbox").bounding_box()["x"], pg.locator("#vbox").bounding_box()["y"])]); pg.mouse.wheel(0, 120)
    pg.keyboard.press("ArrowRight"); pg.keyboard.press("ArrowLeft")
    # dice points, per lesion: click up to 6 across methods
    pts = pg.locator("#dice .hit"); n = pts.count(); step = max(1, n // 6)
    for i in range(0, n, step):
        pts = pg.locator("#dice .hit"); g = pts.nth(i); pg.wait_for_timeout(700); g.evaluate("e => e.scrollIntoView({block: 'center'})"); pg.wait_for_timeout(100); bb = g.locator("circle.m").bounding_box()
        pg.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
        if not pg.locator("#tip").is_visible(): print("NO TIP", i, bb, pg.evaluate("([x,y]) => {const e=document.elementFromPoint(x,y); return e.outerHTML.slice(0,200)}", [bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2])); raise SystemExit(2)
        pg.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2); stats["points_lesion"] += 1
        pg.wait_for_function("() => [...document.querySelectorAll('#vbox img')].every(i => i.complete)")
        stats["views"] += 1; stats["view_imgs_ok"] += imgs_ok(); stats["opened"].append("dice-lesion:" + pg.locator("#tbody tr.cur").get_attribute("data-id"))
    # per case
    pg.click("#dc"); pg.locator("#dice").screenshot(path=f"{OUT}/06_dice_case.png")
    pts = pg.locator("#dice .hit"); n = pts.count(); step = max(1, n // 5)
    for i in range(0, n, step):
        g = pg.locator("#dice .hit").nth(i); pg.wait_for_timeout(700); g.evaluate("e => e.scrollIntoView({block: 'center'})"); pg.wait_for_timeout(100); bb = g.locator("circle.m").bounding_box()
        pg.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2); assert pg.locator("#tip").is_visible()
        pg.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2); stats["points_case"] += 1
        pg.wait_for_function("() => [...document.querySelectorAll('#vbox img')].every(i => i.complete)")
        stats["views"] += 1; stats["view_imgs_ok"] += imgs_ok()
    pg.click("#dl")
    # filters: every method, class and site button off/on
    for grp in ("#fm", "#fc", "#fs"):
        for i in range(pg.locator(grp + " button").count()):
            pg.locator(grp + " button").nth(i).click(); stats["filters"] += 1
            if grp != "#fs": pg.locator(grp + " button").nth(i).click(); stats["filters"] += 1
    pg.locator("#fs button").nth(2).click()   # RSS
    pg.locator("#fc button").nth(2).click()   # hide >5
    nb = pg.locator("#bars .hit").count(); pg.locator("#bars .hit").nth(nb - 1).click(); stats["bars"] += 1
    pg.wait_for_function("() => [...document.querySelectorAll('#vbox img')].every(i => i.complete)"); stats["views"] += 1; stats["view_imgs_ok"] += imgs_ok()
    pg.screenshot(path=f"{OUT}/07_filtered.png", full_page=True)
    pg.locator("#fs button").nth(0).click(); pg.locator("#fc button").nth(2).click()
    pg.click("#mb"); assert pg.locator("#mbox").is_visible(); pg.locator("#mbox").screenshot(path=f"{OUT}/08_methods.png"); pg.keyboard.press("Escape")
    text = pg.inner_text("body")
    b.close()

opened = stats.pop("opened")
classes = {o.split(":")[1].split("_")[1][0] for o in opened}
print(json.dumps(dict(page_errors=errs, console_errors=cons, bad_responses=bad[:20], n_bad=len(bad), **stats,
                      distinct_lesions_opened=len({o.split(":")[1] for o in opened})), indent=1))
sys.exit(1 if errs or cons or bad or stats["view_imgs_ok"] != stats["views"] + stats["method_switch"] else 0)
