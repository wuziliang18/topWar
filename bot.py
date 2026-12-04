"""Top War auto bot over CDP (no real mouse). Loop: close popups, collect coins, claim task bar, build gold mines, merge mines."""
import os, re, time, logging, cv2, numpy as np
from cdp import Page
from ocr import ocr

D = os.path.dirname(os.path.abspath(__file__))
TMP = os.path.join(D, "_ocr.png")
logging.basicConfig(filename=os.path.join(D, "bot.log"), level=logging.INFO,
                    format="%(asctime)s %(message)s", datefmt="%m-%d %H:%M:%S")
log = logging.info
T = {n: cv2.imread(os.path.join(D, f"tpl_{n}.png")) for n in ("coin", "coin2", "x", "back", "mine", "ok", "flask", "x2")}
BAD = ("战斗", "充值", "购买", "钻石", "招募")  # never click areas with these words


LAST_SCALE = 1.0
SCALES = (1.0, 0.9, 1.1, 0.8, 1.2, 0.7, 1.3, 0.6, 1.4, 1.5, 0.5, 1.6, 1.7)


def find(img, tpl, thr, gap=20):
    return [(x, y) for x, y, _ in find3(img, tpl, thr, gap)]


def find3(img, tpl, thr, gap=20):
    """Template matches at the best-fitting zoom scale (the map can be zoomed)."""
    best = None
    for s in SCALES:
        t = tpl if s == 1.0 else cv2.resize(tpl, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        r = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
        if best is None or r.max() > best[0].max():
            best = (r, t.shape[:2], s)
    r, (h, w), sc = best
    global LAST_SCALE
    LAST_SCALE = sc
    ys, xs = np.where(r > thr)
    pts = []
    for x, y in sorted(zip(xs, ys), key=lambda p: -r[p[1], p[0]]):
        if all(abs(x - a) > gap or abs(y - b) > gap for a, b in pts):
            pts.append((x, y))
    return [(int(x + w / 2), int(y + h / 2), float(r[y, x])) for x, y in pts]


def on_map(x, y):
    """Point is on the playfield, not under the HUD."""
    if y < 160 and x < 320 or y < 90 or y > 805:
        return False
    if 560 < x < 1040 and y > 670:  # bottom bar + task strip
        return False
    return x < 1500


def red_dots(img, box):
    """Centers of small red notification dots inside box."""
    x0, y0, x1, y1 = box
    sub = img[y0:y1, x0:x1]
    b, g, r = cv2.split(sub.astype(int))
    mask = ((r > 180) & (g < 110) & (b < 90) & (r - g > 100)).astype(np.uint8)
    n, _, st, cen = cv2.connectedComponentsWithStats(mask)
    return [(int(cen[i][0]) + x0, int(cen[i][1]) + y0) for i in range(1, n) if 40 <= st[i][4] <= 400
            and 0.6 < st[i][2] / max(st[i][3], 1) < 1.6]


def text(img, box=None, scale=1):
    x0, y0 = 0, 0
    if box:
        x0, y0, x1, y1 = box
        img = img[y0:y1, x0:x1]
    if scale != 1:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    cv2.imwrite(TMP, img)
    return [(t, x0 + cx / scale, y0 + cy / scale) for t, cx, cy, _, _ in ocr(TMP)]


PAUSE = os.path.join(D, "PAUSE")


class Paused(Exception):
    pass


def check_pause():
    if os.path.exists(PAUSE):
        raise Paused()


class Bot:
    def __init__(self):
        self.p = Page()

    def shot(self):
        return self.p.screenshot()

    def click(self, x, y, wait=1.0):
        check_pause()
        self.p.click(x, y)
        time.sleep(wait)

    def at_base(self, img=None):
        img = self.shot() if img is None else img
        return any("建造" in t or "世界" in t for t, _, _ in text(img, (560, 760, 1040, 830)))

    def close_popups(self):
        for _ in range(6):
            img = self.shot()
            if self.at_base(img):
                return True
            ok = [(x, y) for t, x, y in text(img, (600, 600, 1000, 760)) if t.strip() == "好的"]
            hit = ok or find(img, T["x"], 0.8) or find(img, T["x2"], 0.8) or find(img, T["back"], 0.8)
            if hit:
                log(f"close popup at {hit[0]}")
                self.click(*hit[0], wait=1.5)
            else:
                self.p.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
                self.p.call("Input.dispatchKeyEvent", type="keyUp", key="Escape", code="Escape", windowsVirtualKeyCode=27)
                time.sleep(1.5)
        log("not at base after closing popups")
        return False

    def collect(self):
        img = self.shot()
        pts = find(img, T["coin"], 0.75) or find(img, T["coin2"], 0.7)
        for x, y in pts:
            self.click(x, y, wait=0.4)
        if pts:
            log(f"collected {len(pts)} coin bubbles")

    def claim_task(self):
        for t, x, y in text(self.shot(), (640, 690, 960, 728)):
            prog = re.search(r"(\d+(?:\.\d+)?[KMB]?)\s*/\s*(\d+(?:\.\d+)?[KMB]?)", t.replace("（", "(").replace("）", ")"))
            if prog and prog.group(1) != prog.group(2):
                continue  # task not finished yet
            if t.startswith("领取") or "奖励" in t:
                log(f"claim task: {t}")
                self.click(x, y, wait=2)
                self.close_popups()
                return True
        return False

    def build(self):
        self.click(625, 800, wait=2)
        card = [(x, y) for t, x, y in text(self.shot(), (600, 650, 1020, 829)) if "金矿" in t or "金礦" in t]
        if card:
            self.click(card[0][0], card[0][1] - 20, wait=1.5)
        btn = [(x, y) for t, x, y in text(self.shot(), (600, 650, 1020, 829)) if "点击建造" in t]
        if not btn:
            log("build panel: no 点击建造")
            return self.close_build()
        built = 0
        self.click(*btn[0], wait=2)
        for _ in range(20):
            img = self.shot()
            msgs = "".join(t for t, _, _ in text(img, (500, 200, 1100, 320)))
            if "探索" in msgs or "不足" in msgs or "上限" in msgs:
                log(f"build stop: {msgs}")
                break
            ok = find(img, T["ok"], 0.8)
            if not ok:
                break
            self.click(*ok[0], wait=2)
            built += 1
        log(f"built {built} gold mines")
        self.close_build()

    def close_build(self):
        img = self.shot()
        for c in find(img, cv2.imread(os.path.join(D, "tpl_cancel.png")), 0.8)[:1]:
            self.click(*c, wait=1.2)
        self.click(1250, 560, wait=1.5)
        self.close_popups()

    def mine_templates(self):
        out = {}
        for f in os.listdir(D):
            m = re.fullmatch(r"tpl_mine_(\d+)\.png", f)
            if m:
                out[int(m.group(1))] = cv2.imread(os.path.join(D, f))
        return out

    def classify(self, img, tpls):
        """{level: [(x,y)]} using per-level sprite templates; a spot goes to its best-scoring level."""
        hits = []
        for lv, t in tpls.items():
            for x, y, sc in find3(img, t, 0.8, gap=30):
                hits.append((sc, lv, x, y))
        taken, mines = [], {}
        for sc, lv, x, y in sorted(hits, reverse=True):
            if on_map(x, y) and all(abs(x - a) > 30 or abs(y - b) > 30 for a, b in taken):
                taken.append((x, y))
                mines.setdefault(lv, []).append((x, y))
        return mines

    def merge(self):
        self.collect()
        tpls = self.mine_templates()
        mines = self.classify(self.shot(), tpls)
        log(f"mines by level: { {k: len(v) for k, v in sorted(mines.items())} }")
        for lv in sorted(mines):
            ps = mines[lv]
            if len(ps) < 2:
                continue
            a, b = ps[0], ps[1]
            self.click(*a, wait=1.0)
            self.p.drag(a[0], a[1], b[0], b[1], steps=25)
            time.sleep(2.5)
            log(f"merge lv{lv} {a}->{b}")
            self.close_popups()
            if lv + 1 not in tpls:
                self.collect()
                img = self.shot()
                find3(img, tpls[lv], 0.5)
                h, w = (round(v * LAST_SCALE) for v in tpls[lv].shape[:2])
                crop = img[b[1] - h // 2:b[1] - h // 2 + h, b[0] - w // 2:b[0] - w // 2 + w]
                cv2.imwrite(os.path.join(D, f"tpl_mine_{lv + 1}.png"), crop)
                log(f"learned template lv{lv + 1}")
            return 1
        return 0

    def tech(self):
        hit = find(self.shot(), T["flask"], 0.75)
        if not hit:
            return
        self.click(*hit[0], wait=2.5)
        if not any("指挥所" in t for t, _, _ in text(self.shot(), (590, 70, 1010, 110))):
            log("tech panel did not open")
            return self.close_popups()
        done = 0
        for _ in range(12):
            dots = red_dots(self.shot(), (590, 230, 1010, 820))
            if not dots:
                break
            progressed = False
            for dx, dy in dots:
                self.click(dx - 36, dy + 36, wait=1.8)
                words = text(self.shot(), (600, 190, 1000, 710))
                btn = [(x, y) for t, x, y in words if "研究科技" in t]
                name = next((t for t, x, y in words if 205 < y < 240), "?")
                if btn and not any(k in "".join(t for t, _, _ in words) for k in ("充值", "购买", "钻石")):
                    self.click(*btn[0], wait=2.5)
                    log(f"research {name}")
                    done += 1
                    progressed = True
                    break
                x = find(self.shot(), T["x"], 0.8)
                if x:
                    self.click(*x[0], wait=1.2)
            if not progressed:
                break
        log(f"tech upgrades: {done}")
        self.close_popups()

    def slow_drag(self, a, b):
        check_pause()
        c = self.p.call
        c("Input.dispatchMouseEvent", type="mouseMoved", x=a[0], y=a[1])
        c("Input.dispatchMouseEvent", type="mousePressed", x=a[0], y=a[1], button="left", clickCount=1)
        time.sleep(0.4)
        for k in range(1, 21):
            c("Input.dispatchMouseEvent", type="mouseMoved", x=a[0] + (b[0] - a[0]) * k / 20,
              y=a[1] + (b[1] - a[1]) * k / 20, button="left", buttons=1)
            time.sleep(0.03)
        time.sleep(0.4)
        c("Input.dispatchMouseEvent", type="mouseReleased", x=b[0], y=b[1], button="left", clickCount=1)

    def recenter(self, target=(820, 560)):
        """Pan so the HQ flask bubble sits at target; the camera drifts after task claims."""
        for _ in range(4):
            hit = find(self.shot(), T["flask"], 0.68)
            if not hit:
                log("recenter: HQ not visible")
                return False
            dx, dy = target[0] - hit[0][0], target[1] - hit[0][1]
            if abs(dx) < 50 and abs(dy) < 50:
                return True
            dx, dy = max(-450, min(450, dx)), max(-300, min(300, dy))
            sx = 1350 if dx < 0 else 1350 - dx
            sy = 380 - min(0, dy) if dy < 0 else 380
            sx, sy = max(1050, min(1450, sx)), max(150, min(600, sy))
            self.slow_drag((sx, sy), (sx + dx, sy + dy))
            time.sleep(1.2)
        return True

    def merge_units(self, max_merges=10):
        """Units and other buildings: tpl_u_*.png; any template with 2+ copies on screen gets a pair merged."""
        done = 0
        for _ in range(max_merges):
            img = self.shot()
            tfiles = sorted(f for f in os.listdir(D) if f.startswith("tpl_u_") and f.endswith(".png"))
            pair = None
            for f in tfiles:
                t = cv2.imread(os.path.join(D, f))
                hits = [(x, y) for x, y, sc in find3(img, t, 0.9, gap=15) if on_map(x, y)]
                if len(hits) >= 2:
                    a = hits[0]
                    b = min(hits[1:], key=lambda h: (h[0] - a[0]) ** 2 + (h[1] - a[1]) ** 2)
                    pair = (f, a, b, t)
                    break
            if not pair:
                break
            f, a, b, t = pair
            self.slow_drag(a, b)
            time.sleep(2)
            log(f"merge {f} {a}->{b}")
            done += 1
            self.close_popups()
            img = self.shot()
            find3(img, t, 0.5)
            h, w = (round(v * LAST_SCALE) for v in t.shape[:2])
            crop = img[b[1] - h // 2:b[1] - h // 2 + h, b[0] - w // 2:b[0] - w // 2 + w]
            known = any(find3(crop, cv2.imread(os.path.join(D, g)), 0.85) for g in tfiles
                        if cv2.imread(os.path.join(D, g)).shape[0] <= crop.shape[0])
            hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV) if crop.size else None
            grassy = crop.size and ((hsv[:, :, 0] > 30) & (hsv[:, :, 0] < 60) & (hsv[:, :, 1] > 110)).mean() > 0.45
            if not known and crop.size and not grassy:
                name = f"tpl_u_auto_{int(time.time())}.png"
                cv2.imwrite(os.path.join(D, name), crop)
                log(f"learned {name}")
        return done

    def cycle(self):
        if not self.close_popups():
            return
        self.recenter()
        self.collect()
        for _ in range(6):
            if not self.claim_task():
                break
        self.tech()
        self.recenter()
        self.merge_units()
        self.recenter()
        for _ in range(8):
            if not self.merge():
                break
            self.claim_task()


if __name__ == "__main__":
    import sys
    once = "--once" in sys.argv
    while True:
        if os.path.exists(PAUSE):
            time.sleep(5)
            continue
        try:
            Bot().cycle()
        except Paused:
            log("paused")
            continue
        except Exception as e:
            log(f"error: {e!r}")
        if once:
            break
        time.sleep(90)
