"""Top War auto bot over CDP (no real mouse). Loop: close popups, collect coins, claim task bar, build gold mines, merge mines."""
import json, os, re, time, logging, cv2, numpy as np
from cdp import Page
from ocr import ocr
from pairs import find_pairs

D = os.path.dirname(os.path.abspath(__file__))
TMP = os.path.join(D, "_ocr.png")
logging.basicConfig(filename=os.path.join(D, "bot.log"), level=logging.INFO,
                    format="%(asctime)s %(message)s", datefmt="%m-%d %H:%M:%S")
log = logging.info
T = {n: cv2.imread(os.path.join(D, f"tpl_{n}.png")) for n in ("coin", "coin2", "x", "back", "mine", "ok", "flask", "x2", "back2")}
# panels the bot must not work in: battles, hero draws, shops. Title text, matched by substring.
IGNORE = ("沙盘演习", "每日军情", "战锤入侵", "商店", "充值", "礼包", "竞技", "远征")
CLAIM = ("领取奖励", "领取", "一键领取", "全部领取", "免费领取", "领取全部", "确定", "好的", "收下", "点击领取")
MONEY = ("充值", "购买", "钻石", "JPY", "USD", "$", "¥", "元")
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


class StepTimeout(Exception):
    pass


class Stuck(Exception):
    pass


STEP_SECONDS = 180      # one step may not run longer than this
SAME_LIMIT = 6          # this many clicks in a row with no visible change = stuck


# Pause button shown in the page header of the bot Chrome. It only flips localStorage.twbot_pause;
# the bot reads that flag before every click. __twbotBeat is the bot's heartbeat for the label.
BUTTON_JS = r"""
(() => {
  if (window.__twbotBtn) return;
  const b = document.createElement('button');
  window.__twbotBtn = b;
  b.style.cssText = 'position:fixed;top:14px;left:300px;z-index:2147483647;padding:8px 16px;border:0;' +
    'border-radius:18px;font:bold 15px sans-serif;color:#fff;cursor:pointer;box-shadow:0 2px 6px rgba(0,0,0,.3)';
  const paint = () => {
    const paused = localStorage.twbot_pause === '1';
    const alive = Date.now() - (window.__twbotBeat || 0) < 300000;
    const paused2 = paused || window.__twbotFilePause;
    b.textContent = !alive ? '挂机脚本未运行' : paused2 ? '已暂停 · 点我继续' : '挂机中 · 点我暂停';
    b.style.background = !alive ? '#888' : paused2 ? '#d9822b' : '#2e9d4f';
  };
  b.onclick = () => {
    // a pause from ./tw pause also shows as paused here; one click resumes both
    const paused = localStorage.twbot_pause === '1' || window.__twbotFilePause;
    localStorage.twbot_pause = paused ? '0' : '1';
    if (paused) { localStorage.twbot_resume = String(Date.now()); window.__twbotFilePause = false; }
    paint();
  };
  const add = () => { if (document.body) { document.body.appendChild(b); paint(); setInterval(paint, 2000); } else setTimeout(add, 500); };
  add();
})();
"""


class Bot:
    def __init__(self):
        self.p = Page()
        self.install_button()
        self.deadline = None
        self.cooldown = {}          # template file -> time until which we do not try to merge it
        self._thumb = None
        self._same = 0
        self._clicked = False

    def install_button(self):
        try:
            self.p.call("Page.addScriptToEvaluateOnNewDocument", source=BUTTON_JS)
            self.p.call("Runtime.evaluate", expression=BUTTON_JS)
        except Exception as e:
            log(f"button install failed: {e!r}")

    def browser_paused(self):
        """Heartbeat for the in-page button; returns True when paused from the button.
        A resume click in the page also clears a ./tw pause file."""
        r = self.p.call("Runtime.evaluate", returnByValue=True, expression=(
            "(window.__twbotBtn || eval(%s), window.__twbotBeat = Date.now(), window.__twbotFilePause = %s,"
            " [localStorage.twbot_pause === '1', localStorage.twbot_resume || ''])"
            % (json.dumps(BUTTON_JS), "true" if os.path.exists(PAUSE) else "false")))
        paused, resume = r.get("result", {}).get("value") or [False, ""]
        if resume and resume != getattr(self, "_resume_seen", resume):
            if os.path.exists(PAUSE):
                os.remove(PAUSE)
                log("resumed from the page button")
        self._resume_seen = resume
        return bool(paused)

    def check(self):
        if self.browser_paused() or os.path.exists(PAUSE):
            raise Paused()

    def shot(self):
        img = self.p.screenshot()
        th = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (160, 90)).astype(int)
        if self._clicked and self._thumb is not None:
            self._same = self._same + 1 if np.abs(th - self._thumb).mean() < 1.5 else 0
            if self._same >= SAME_LIMIT:
                self._same = 0
                raise Stuck(f"{SAME_LIMIT} clicks without any change on screen")
        self._thumb, self._clicked = th, False
        return img

    def click(self, x, y, wait=1.0):
        self.check()
        if self.deadline and time.time() > self.deadline:
            raise StepTimeout(f"step ran over {STEP_SECONDS}s")
        self._clicked = True
        self.p.click(x, y)
        time.sleep(wait)

    def claim_buttons(self, img):
        words = text(img, (560, 110, 1040, 829))
        if any(m in t for t, _, _ in words for m in ("JPY", "USD", "购买", "充值")) and \
                not any(t.strip() in ("领取", "领取奖励", "一键领取") for t, _, _ in words):
            return []
        return [(x, y) for t, x, y in words if t.strip() in CLAIM or
                (t.strip().startswith("免费") and len(t.strip()) <= 6)]

    def panel_claim(self, max_steps=20):
        """Inside an opened panel: press claim buttons that still work, then visit tabs with red dots."""
        claimed, visited, dead = 0, [], []
        for _ in range(max_steps):
            img = self.shot()
            if self.at_base(img):
                break
            btn = [b for b in self.claim_buttons(img)
                   if all(abs(b[0] - x) > 30 or abs(b[1] - y) > 20 for x, y in dead)]
            if btn:
                self.click(*btn[0], wait=1.5)
                after = self.shot()
                msg = "".join(t for t, _, _ in text(after, (585, 250, 1015, 450)))
                still = [b for b in self.claim_buttons(after)
                         if abs(b[0] - btn[0][0]) < 30 and abs(b[1] - btn[0][1]) < 20]
                if "没有" in msg or "不足" in msg or "未达" in msg or still:
                    dead.append(btn[0])
                else:
                    claimed += 1
                    # reward popup: dismiss with its own confirm if any
                    for t, x, y in text(self.shot(), (560, 300, 1040, 829)):
                        if t.strip() in ("好的", "确定"):
                            self.click(x, y, wait=1.2)
                            break
                continue
            if any(k in self.title(img) for k in IGNORE):
                break
            dots = [d for d in red_dots(img, (585, 110, 1015, 270))
                    if all(abs(d[0] - a) > 25 or abs(d[1] - b) > 25 for a, b in visited)]
            if not dots:
                break
            d = dots[0]
            visited.append(d)
            dead = []                       # new tab, buttons may differ
            self.click(d[0] - 30, d[1] + 18, wait=2)
        return claimed

    def red_dot_sweep(self):
        """HUD icons with red dots: open each, claim what is free, close."""
        img = self.shot()
        icons = []
        for x, y in red_dots(img, (0, 60, 1600, 760)):
            if x > 1470 and y < 125:          # shop
                continue
            if 180 < x < 320 and y < 100:     # diamond counter
                continue
            if x > 1500 or x < 80:            # right / left HUD columns
                icons.append((x - 22, y + 22))
            elif 655 < x < 700 and y > 660:   # task list icon (the one left of it is battle modes)
                icons.append((x - 18, y + 18))
        total = 0
        for ix, iy in icons:
            self.click(ix, iy, wait=2.5)
            name = self.title()
            if any(k in name for k in IGNORE):
                log(f"red dot {ix},{iy} {name}: ignored")
                self.close_popups()
                continue
            got = self.panel_claim()
            words = [t for t, _, _ in text(self.shot(), (585, 65, 1015, 110))]
            log(f"red dot {ix},{iy} {''.join(words)[:12]}: claimed {got}")
            total += got
            self.close_popups()
        return total

    def at_base(self, img=None):
        img = self.shot() if img is None else img
        words = text(img, (560, 760, 1040, 830))
        # 建造 bottom-left plus 世界 bottom-right; a tutorial hand can hide part of 建造, so either is enough
        if not any((t.strip() in ("建造", "建") and x < 700) or (t.strip() == "世界" and x > 900) for t, x, _ in words):
            return False
        # a dimmed overlay popup still shows the build button underneath
        return not (find(img, T["x"], 0.8) or find(img, T["x2"], 0.8) or find(img, T["back"], 0.8))

    def title(self, img=None):
        img = self.shot() if img is None else img
        return "".join(t for t, _, _ in text(img, (640, 65, 960, 112)))

    def close_popups(self):
        tried = []
        for _ in range(8):
            img = self.shot()
            if self.at_base(img):
                return True
            ok = [(x, y) for t, x, y in text(img, (560, 300, 1040, 829)) if t.strip() in ("好的", "确定")][:1]
            cands = ok + find(img, T["back"], 0.7) + find(img, T["back2"], 0.75) + \
                find(img, T["x"], 0.8) + find(img, T["x2"], 0.8)
            cands = [c for c in cands if tried.count(c) < 2]   # a button that did nothing twice is skipped
            if cands:
                log(f"close popup at {cands[0]}")
                tried.append(cands[0])
                self.click(*cands[0], wait=1.5)
            else:
                self.p.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
                self.p.call("Input.dispatchKeyEvent", type="keyUp", key="Escape", code="Escape", windowsVirtualKeyCode=27)
                time.sleep(1.5)
                tried = []
        log("ERROR not at base after closing popups")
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

    BUILD_CARDS = {"兵工厂": 679, "金矿": 800}   # card x in the build panel (OCR misreads 兵工厂)

    def build(self, kind="金矿", n=1):
        self.click(625, 800, wait=2)
        self.click(self.BUILD_CARDS[kind], 720, wait=1.5)
        btn = [(x, y) for t, x, y in text(self.shot(), (560, 600, 1060, 829)) if "点击建造" in t]
        if not btn:
            log(f"build {kind}: no 点击建造")
            return self.close_build()
        built = 0
        self.click(*btn[0], wait=2)
        for _ in range(n):
            img = self.shot()
            msgs = "".join(t for t, _, _ in text(img, (500, 200, 1100, 320)))
            if "探索" in msgs or "不足" in msgs or "上限" in msgs:
                log(f"build {kind} stop: {msgs}")
                break
            ok = find(img, T["ok"], 0.8)
            if not ok:
                break
            self.click(*ok[0], wait=2)
            built += 1
        log(f"built {built} {kind}")
        self.close_build()
        return built

    def build_both(self, n=3):
        """A few factories and mines per cycle; the merge steps that follow combine them up to the max level."""
        for kind in ("兵工厂", "金矿"):
            self.close_popups()
            self.build(kind, n)

    def hero_recruit(self):
        """Free daily pulls in 普通招募 and 技能研究 (5 each). The result page's 招募1次 costs tickets: never pressed."""
        self.click(1556, 515, wait=2.5)
        if not any("英雄招募" in t for t, _, _ in text(self.shot(), (600, 740, 1000, 829))):
            log("hero recruit: no entry")
            return
        self.click(870, 770, wait=3)
        pulls = 0
        for tab in ((620, 770), (995, 770)):
            self.click(*tab, wait=2.5)
            for _ in range(5):
                words = text(self.shot(), (560, 560, 1040, 700))
                if not any(t == "免费" for t, _, _ in words) or any("0/5" in t for t, _, _ in words):
                    break
                self.click(699, 650, wait=4)
                if any("点击任意位置关闭" in t for t, _, _ in text(self.shot(), (560, 780, 1040, 829))):
                    self.click(800, 150, wait=2)
                pulls += 1
        log(f"hero recruit: {pulls} free pulls")
        for _ in range(3):                     # recruit page, then hero list: back out of both
            if self.at_base():
                break
            self.click(615, 88, wait=1.5)
        self.close_popups()

    def _use_dotted_items(self, per_item):
        used, done = 0, []
        for _ in range(6):
            dots = [d for d in red_dots(self.shot(), (590, 200, 1010, 560))
                    if all(abs(d[0] - e[0]) > 20 or abs(d[1] - e[1]) > 20 for e in done)]
            if not dots:
                break
            dx, dy = dots[0]
            done.append(dots[0])
            self.click(dx - 28, dy + 26, wait=1.5)
            name = "".join(t for t, _, _ in text(self.shot(), (590, 580, 900, 610)))
            if "芯片" in name:                    # 技能芯片 is exchanged elsewhere; 使用 does nothing
                continue
            for _ in range(per_item):
                img = self.shot()
                # selection jumps to the next item once one runs out: only keep using the dotted one
                if "".join(t for t, _, _ in text(img, (590, 580, 900, 610))) != name or \
                        not any(t == "使用" for t, _, _ in text(img, (700, 760, 900, 810))):
                    break
                self.click(800, 785, wait=2)
                self.click(800, 110, wait=1.5)     # close 恭喜获得 by tapping the title bar
                used += 1
            log(f"bag: used {name}")
        return used

    def open_boxes(self, per_item=10):
        """Every item whose name ends in 箱 (宝箱, 装备箱 ...) in the special tab gets used."""
        used = 0
        for row in range(4):
            for col in range(5):
                cell = (640 + col * 80, 260 + row * 88)
                self.click(*cell, wait=1.2)
                name = "".join(t for t, _, _ in text(self.shot(), (590, 580, 900, 610)))
                if "箱" not in name:
                    continue
                for _ in range(per_item):
                    img = self.shot()
                    if "".join(t for t, _, _ in text(img, (590, 580, 900, 610))) != name or \
                            not any(t == "使用" for t, _, _ in text(img, (700, 760, 900, 810))):
                        break
                    self.click(800, 785, wait=2)
                    self.click(800, 110, wait=1.5)
                    used += 1
                log(f"bag: opened {name}")
        return used

    def use_bag_items(self, per_item=10):
        """Backpack: items with a red dot (boxes, chips) are used, up to per_item each per cycle."""
        self.click(1556, 703, wait=2.5)
        if not any("背包" in t for t, _, _ in text(self.shot(), (700, 70, 900, 110))):
            log("bag: did not open")
            return self.close_popups()
        used = 0
        for tab in [None] + [(x - 32, y + 18) for x, y in red_dots(self.shot(), (590, 120, 1010, 140))]:
            if tab:
                self.click(*tab, wait=2)
            used += self._use_dotted_items(per_item)
        log(f"bag: used {used} items")
        self.close_popups()

    def press_word(self, words, box=(560, 560, 1040, 829), wait=2):
        hit = [(x, y) for t, x, y in text(self.shot(), box) if any(w in t for w in words)]
        if hit:
            self.click(*hit[0], wait=wait)
        return bool(hit)

    def alliance(self):
        """联盟帮助 帮助全部, 联盟礼物 一键领取. The alliance shop is never opened."""
        done = []
        for card, words in (((853, 506), ("帮助全部",)), ((851, 586), ("一键领取",))):
            self.close_popups()
            self.click(1556, 578, wait=2.5)
            if not any(t == "联盟" for t, _, _ in text(self.shot(), (700, 70, 900, 110))):
                log("alliance: panel did not open")
                break
            self.click(*card, wait=2.5)
            if card == (853, 506):
                # 帮助全部 OCR is flaky (stylised font); the button sits at a fixed spot under the 联盟帮助 title
                if any("帮助" in t for t, _, _ in text(self.shot(), (700, 130, 900, 165))):
                    self.click(800, 631, wait=2)
                    done.append("帮助全部")
            elif self.press_word(words):
                done.append(words[0])
        log(f"alliance: {done}")
        self.close_popups()

    def mail(self):
        """Mail categories with a red dot: 一键领取 if present, then 全部已读."""
        self.click(1556, 640, wait=2.5)
        if not any("邮件" in t for t, _, _ in text(self.shot(), (640, 62, 960, 118))):
            return self.close_popups()
        rows = [y for x, y in red_dots(self.shot(), (900, 140, 1010, 700))]
        for y in rows:
            self.click(712, y + 34, wait=2.5)
            got = [w for w in ("一键领取", "全部已读") if self.press_word((w,), (560, 740, 1040, 829))]
            log(f"mail row {y}: {got}")
            self.click(615, 88, wait=2)
        self.close_popups()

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
            dots = red_dots(self.shot(), (590, 175, 1010, 820))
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
        self.check()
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

    def zoom_fix(self):
        """Keep the map zoom near the one the templates were cut at (flask bubble ~30px)."""
        for _ in range(8):
            img = self.shot()
            hits = find3(img, T["flask"], 0.68)
            if not hits:
                return
            if 1.2 <= LAST_SCALE <= 1.45:
                return
            dy = -120 if LAST_SCALE < 1.2 else 120
            x, y = hits[0][0], hits[0][1]
            self.p.call("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=0, deltaY=dy)
            time.sleep(1.0)

    def recenter(self, target=(820, 560)):
        """Pan so the HQ flask bubble sits at target; the camera drifts after task claims."""
        self.zoom_fix()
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

    def troop_view(self):
        """Pan so the troop area (left of and below HQ) fills the screen, then zoom in two notches."""
        self.recenter(target=(1050, 300))
        for _ in range(2):
            self.p.call("Input.dispatchMouseEvent", type="mouseWheel", x=600, y=550, deltaX=0, deltaY=-120)
            time.sleep(0.8)
        time.sleep(0.8)

    def merge_lookalikes(self, max_merges=20):
        """Template-free: any two identical things on grass get merged. A pair that does not merge is skipped."""
        self.troop_view()
        failed, done = [], 0
        for _ in range(max_merges + 4):
            if done >= max_merges:
                break
            self.collect()
            img = self.shot()
            pairs = [(sc, a, b) for sc, a, b in find_pairs(img, on_map)
                     if all(abs(a[0] - fa[0]) > 25 or abs(a[1] - fa[1]) > 25 for fa in failed)]
            if not pairs:
                break
            sc, a, b = min(pairs, key=lambda q: (q[1][0] - q[2][0]) ** 2 + (q[1][1] - q[2][1]) ** 2)
            self.click(*a, wait=0.8)
            self.slow_drag(a, b)
            time.sleep(1.2)
            toast = "".join(w for w, _, _ in text(self.shot(), (450, 180, 1150, 340)))
            time.sleep(0.8)
            self.close_popups()
            after = find_pairs(self.shot(), on_map)
            if any(abs(a[0] - x[1][0]) < 15 and abs(a[1] - x[1][1]) < 15 for x in after):
                failed.append(a)
                log(f"lookalike {a}->{b} did not merge {toast[:30]}")
            else:
                done += 1
                log(f"lookalike merge {a}->{b} ({sc:.2f})")
        return done

    def troops_until_max(self, rounds=6):
        """Train on every idle factory, merge troops, repeat until a round merges nothing."""
        for i in range(rounds):
            self.deadline = time.time() + STEP_SECONDS
            self.recenter()
            self.train()
            time.sleep(12)                    # a unit takes about 10s
            self.recenter()
            n = self.merge_units() or 0
            self.recenter()
            self.gather_troops()
            log(f"troops round {i + 1}: {n} merges")
            if n == 0:
                break

    def troop_spots(self):
        """Positions of troops (templates up to 40px; factory templates are bigger)."""
        img = self.shot()
        spots = []
        for f in sorted(os.listdir(D)):
            if not (f.startswith("tpl_u_") and f.endswith(".png")) or f == "tpl_u_factory.png":
                continue
            t = cv2.imread(os.path.join(D, f))
            if t.shape[0] > 40:
                continue
            for x, y, _ in find3(img, t, 0.88, gap=15):
                if on_map(x, y) and all(abs(x - a) > 20 or abs(y - b) > 20 for a, b in spots):
                    spots.append((x, y))
        return img, spots

    def gather_troops(self, max_moves=8):
        """Drag stray troops onto empty grass next to the biggest troop cluster, so they sit together."""
        from pairs import grass_mask
        img, spots = self.troop_spots()
        if len(spots) < 3:
            return
        # cluster centre: the troop with the most other troops within 150px
        cx, cy = max(spots, key=lambda p: sum((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 < 150 ** 2 for q in spots))
        g = grass_mask(img)
        H, W = g.shape
        free = []
        for y in range(40, H - 40, 20):
            for x in range(40, W - 40, 20):
                if on_map(x, y) and g[y - 18:y + 18, x - 18:x + 18].mean() > 0.92:
                    free.append((x, y))
        stray = sorted((p for p in spots if (p[0] - cx) ** 2 + (p[1] - cy) ** 2 > 180 ** 2),
                       key=lambda p: -((p[0] - cx) ** 2 + (p[1] - cy) ** 2))
        moved = 0
        for p in stray[:max_moves]:
            near = [q for q in free if (q[0] - cx) ** 2 + (q[1] - cy) ** 2 < 170 ** 2]
            if not near:
                break
            dest = min(near, key=lambda q: (q[0] - cx) ** 2 + (q[1] - cy) ** 2)
            self.click(*p, wait=0.8)
            self.slow_drag(p, dest)
            time.sleep(1.5)
            free = [q for q in free if abs(q[0] - dest[0]) > 40 or abs(q[1] - dest[1]) > 40]
            moved += 1
        self.close_popups()
        log(f"gather: moved {moved} troops toward {cx, cy}")

    def merge_units(self, max_merges=20):
        """Units and other buildings: tpl_u_*.png; any template with 2+ copies on screen gets a pair merged."""
        done, failed = 0, []
        for _ in range(max_merges):
            img = self.shot()
            tfiles = sorted(f for f in os.listdir(D) if f.startswith("tpl_u_") and f.endswith(".png"))
            pair = None
            for f in tfiles:
                if self.cooldown.get(f, 0) > time.time():
                    continue
                t = cv2.imread(os.path.join(D, f))
                hits = [(x, y) for x, y, sc in find3(img, t, 0.9, gap=15) if on_map(x, y)
                        and all(abs(x - fx) > 20 or abs(y - fy) > 20 for fx, fy in failed)]
                if len(hits) >= 2:
                    a = hits[0]
                    b = min(hits[1:], key=lambda h: (h[0] - a[0]) ** 2 + (h[1] - a[1]) ** 2)
                    pair = (f, a, b, t)
                    break
            if not pair:
                break
            f, a, b, t = pair
            self.slow_drag(a, b)
            time.sleep(1.2)
            toast = "".join(w for w, _, _ in text(self.shot(), (450, 180, 1150, 340)))
            time.sleep(0.8)
            self.close_popups()
            still = [(x, y) for x, y, sc in find3(self.shot(), t, 0.9, gap=15)
                     if abs(x - a[0]) < 15 and abs(y - a[1]) < 15]
            if still:
                failed.append(a)
                if "训练中" in toast:              # factory still training: try again next round
                    self.cooldown[f] = time.time() + 60
                    log(f"merge {f}: factory busy training")
                elif "科技" in toast or "解锁" in toast or "上限" in toast or "最高" in toast:
                    self.cooldown[f] = time.time() + 1800
                    log(f"merge {f}: max level for now ({toast[:30]}), retry in 30 min")
                else:
                    log(f"merge {f} {a}->{b} did not merge")
                continue
            log(f"merge {f} {a}->{b}")
            done += 1
            img = self.shot()
            h = w = 36                     # fixed size: scaling by the match scale shrank templates each round
            crop = img[b[1] - h // 2:b[1] - h // 2 + h, b[0] - w // 2:b[0] - w // 2 + w]
            if crop.shape[:2] != (36, 36):
                continue                       # clipped by the screen edge
            known = any(find3(crop, cv2.imread(os.path.join(D, g)), 0.85) for g in tfiles
                        if max(cv2.imread(os.path.join(D, g)).shape[:2]) <= 36)
            hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV) if crop.size else None
            grassy = crop.size and ((hsv[:, :, 0] > 30) & (hsv[:, :, 0] < 60) & (hsv[:, :, 1] > 110)).mean() > 0.45
            if not known and crop.shape[:2] == (36, 36) and not grassy:
                name = f"tpl_u_auto_{int(time.time())}.png"
                cv2.imwrite(os.path.join(D, name), crop)
                log(f"learned {name}")
        return done

    def to_base(self):
        if any("主城" in t for t, _, _ in text(self.shot(), (900, 760, 1040, 829))):
            self.click(975, 795, wait=4)

    def radar_icons(self, img):
        icons = []
        for f in sorted(g for g in os.listdir(D) if g.startswith("tpl_radar_") and g != "tpl_radar_.png"):
            icons += [(x, y) for x, y in find(img, cv2.imread(os.path.join(D, f)), 0.75)
                      if 600 < x < 1000 and 170 < y < 540]
        return icons

    def open_radar(self):
        self.to_base()
        self.recenter()
        hit = find(self.shot(), cv2.imread(os.path.join(D, "tpl_radar.png")), 0.7)
        if not hit:
            log("radar: bubble not visible")
            return False
        self.click(*hit[0], wait=2.5)
        return any("雷达" in t for t, _, _ in text(self.shot(), (700, 70, 900, 110)))

    def radar(self, max_tasks=8):
        """Radar tasks: ally help (互助), rescue (救援) and dark legion (攻击, one-click deploy, 出征).
        Costs radar energy only; the paid power boost is never pressed after the free one."""
        if not self.open_radar():
            log("radar: panel did not open")
            return self.close_popups()
        words = text(self.shot(), (840, 630, 1000, 690))
        if any("功率" in t for t, _, _ in words) and any("免费" in t for t, _, _ in words):
            self.click(916, 657, wait=2)
            log("radar: free power boost")
        sent, tried = 0, []
        for _ in range(max_tasks):
            icons = [p for p in self.radar_icons(self.shot())
                     if all(abs(p[0] - q[0]) > 15 or abs(p[1] - q[1]) > 15 for q in tried)]
            if not icons:
                break
            tried.append(icons[0])
            self.click(*icons[0], wait=2)
            words = text(self.shot(), (620, 200, 980, 690))
            kind = next((t for t, x, y in words if "任务" in t or "军团" in t), "?")
            claim = [(x, y) for t, x, y in words if "领取" in t]
            if claim:
                self.click(*claim[0], wait=2)
                log(f"radar: claimed {kind}")
                self.close_popups()
                if not self.open_radar():
                    break
                continue
            go = [(x, y) for t, x, y in words if t == "前往"]
            if not go:
                log(f"radar: {kind} not ready")
                self.click(800, 720, wait=1.5)
                continue
            self.click(*go[0], wait=4)
            words = text(self.shot(), (560, 100, 1040, 720))
            act = [(t, x, y) for t, x, y in words if "互助" in t or "救援" in t or t.startswith("攻击")]
            if not act:
                log(f"radar: {kind} unknown buttons {[t for t, _, _ in words][:12]}")
            elif act[0][0].startswith("攻击"):
                self.click(act[0][1], act[0][2], wait=3)
                deploy = [(x, y) for t, x, y in text(self.shot(), (900, 600, 1150, 720)) if "上阵" in t]
                if deploy:
                    self.click(*deploy[0], wait=2)
                # 出征 glows and OCR often misses it; the formation screen is recognised by its hint text
                if any("上阵" in t for t, _, _ in text(self.shot(), (150, 640, 1150, 740))):
                    self.click(800, 372, wait=3)
                    sent += 1
                    log(f"radar: {kind} attack sent")
                else:
                    log(f"radar: {kind} no 出征 (march queue full?)")
                    self.close_popups()
            else:
                self.click(act[0][1], act[0][2], wait=3)
                sent += 1
                log(f"radar: {kind} {act[0][0]} sent")
            if not self.open_radar():
                break
        self.close_popups()
        self.to_base()
        return sent

    def run_step(self, name, fn):
        self.deadline = time.time() + STEP_SECONDS
        self._same = 0
        try:
            fn()
        except (StepTimeout, Stuck) as e:
            log(f"ERROR step {name}: {e}; skipping to next step")
            self.deadline = None
            try:
                self.to_base()
                self.close_popups()
            except (StepTimeout, Stuck):
                pass
        finally:
            self.deadline = None

    def train(self, per_factory=4):
        """Select each factory, press the train icon (right of the paid-offer icon) a few times. Costs gold only."""
        offer = cv2.imread(os.path.join(D, "tpl_offer.png"))
        img = self.shot()
        factories = []
        for f in sorted(os.listdir(D)):
            if f.startswith("tpl_fac_") or f == "tpl_u_factory.png":
                for x, y, _ in find3(img, cv2.imread(os.path.join(D, f)), 0.75 if "roof" in f else 0.8, gap=30):
                    if on_map(x, y) and all(abs(x - a) > 30 or abs(y - b) > 30 for a, b in factories):
                        factories.append((x, y))
        # idle factories carry a Z bubble on the roof; the body is just below it
        for x, y, _ in find3(img, cv2.imread(os.path.join(D, "tpl_z.png")), 0.75, gap=30):
            if on_map(x, y + 30) and all(abs(x - a) > 30 or abs(y + 30 - b) > 30 for a, b in factories):
                factories.append((x, y + 30))
        made = 0
        for fx, fy in factories:
            near = []
            for _ in range(2):              # a tap on an already selected factory deselects it
                self.click(fx, fy - 3, wait=1.2)
                img = self.shot()
                near = [(x, y) for x, y, _ in find3(img, offer, 0.8) if abs(x - fx) < 90 and fy - 90 < y < fy]
                if near:
                    break
            if not near:
                continue
            ox, oy = near[0]
            tx = ox + round(45 * LAST_SCALE)
            for _ in range(per_factory):
                self.click(tx, oy, wait=1.0)
                made += 1
        log(f"train: {len(factories)} factories found, {made} presses")

    def merge_mines(self):
        for _ in range(8):
            if not self.merge():
                break
            self.claim_task()

    def claim_tasks(self):
        for _ in range(6):
            if not self.claim_task():
                break

    def cycle(self):
        if not self.close_popups():
            self.to_base()
            if not self.close_popups():
                return
        for name, fn in (("recenter", self.recenter), ("collect", self.collect),
                         ("build", self.build_both),
                         ("recenter", self.recenter), ("merge mines", self.merge_mines),
                         ("recenter", self.recenter), ("merge buildings", self.merge_units),
                         ("troops", self.troops_until_max),
                         ("tasks", self.claim_tasks), ("tech", self.tech),
                         ("radar", self.radar), ("red dots", self.red_dot_sweep),
                         ("hero recruit", self.hero_recruit), ("bag", self.use_bag_items),
                         ("alliance", self.alliance), ("mail", self.mail)):
            self.run_step(name, fn)


if __name__ == "__main__":
    import sys
    once = "--once" in sys.argv
    bot = None
    while True:
        try:
            bot = bot or Bot()
            if bot.browser_paused() or os.path.exists(PAUSE):
                time.sleep(5)
                continue
            bot.cycle()
        except Paused:
            log("paused")
            continue
        except Exception as e:
            log(f"error: {e!r}")
            bot = None              # reconnect next round (Chrome restarted, tab reloaded)
            time.sleep(10)
        if once:
            break
        for _ in range(18):         # 90s idle, keep the heartbeat fresh for the button label
            time.sleep(5)
            try:
                if bot:
                    bot.browser_paused()
            except Exception:
                bot = None
