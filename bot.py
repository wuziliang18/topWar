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
T = {n: cv2.imread(os.path.join(D, f"tpl_{n}.png")) for n in ("coin", "coin2", "x", "back", "mine", "ok", "flask", "x2", "back2", "bank", "flask2")}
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


def find1(img, tpl, thr, gap=14):
    """Template matches at scale 1.0 only: troop templates are cut at the same fixed zoom they are searched at."""
    r = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
    h, w = tpl.shape[:2]
    ys, xs = np.where(r > thr)
    pts = []
    for x, y in sorted(zip(xs, ys), key=lambda p: -r[p[1], p[0]]):
        if all(abs(x - a) > gap or abs(y - b) > gap for a, b in pts):
            pts.append((x, y))
    return [(int(x + w // 2), int(y + h // 2), float(r[y, x])) for x, y in pts]


def find_flask(img, thr=0.68):
    """HQ flask bubble: yellow while research is waiting, white otherwise."""
    return find3(img, T["flask"], thr) or find3(img, T["flask2"], thr)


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
        H, W = img.shape[:2]
        x0, y0, x1, y1 = max(0, int(box[0])), max(0, int(box[1])), min(W, int(box[2])), min(H, int(box[3]))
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


class JobRequested(Exception):
    pass


class StepTimeout(Exception):
    pass


class Stuck(Exception):
    pass


PAGE_W, PAGE_H = 1600, 829
STEP_SECONDS = 180      # one step may not run longer than this
SAME_LIMIT = 6          # this many clicks in a row with no visible change = stuck

# names of "act:kind" jobs, shown in the page (BUTTON_JS) and in the notification when a job ends
JOB_ACT_NAMES = {"merge": "合并", "build": "造8合1", "build4": "造4合1", "merge2": "合并两次", "train": "全部生产"}
JOB_KIND_NAMES = {"all": "兵和船"}


def job_label(job):
    act, _, kind = job.partition(":")
    return JOB_ACT_NAMES.get(act, act) + JOB_KIND_NAMES.get(kind, kind)


# Pause button shown in the page header of the bot Chrome. It only flips localStorage.twbot_pause;
# the bot reads that flag before every click. __twbotBeat is the bot's heartbeat for the label.
BUTTON_JS = r"""
(() => {
  if (window.__twbotBtn8) return;
  if (window.__twbotBtn) window.__twbotBtn.remove();     // an older version of these buttons
  document.querySelectorAll('[data-twbot-jobs]').forEach(e => e.remove());   // every older copy of the job buttons
  const b = document.createElement('button');
  window.__twbotBtn = window.__twbotBtn8 = b;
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
  // building jobs: the bot runs the clicked one next (even while paused), then goes back to what it was doing
  const jobs = window.__twbotJobs = document.createElement('div');
  jobs.dataset.twbotJobs = '1';
  jobs.style.cssText = 'position:fixed;top:14px;left:470px;z-index:2147483647;display:flex;gap:6px;align-items:center';
  const status = document.createElement('span');
  status.style.cssText = 'font:bold 13px sans-serif;color:#333;margin-left:6px';
  // one 「建筑工具」 button; the jobs sit in a drop-down under it, a row per kind
  const menuBtn = document.createElement('button');
  menuBtn.textContent = '建筑工具 ▾';
  menuBtn.style.cssText = 'padding:6px 12px;border:0;border-radius:14px;font:bold 13px sans-serif;color:#fff;' +
    'cursor:pointer;background:#3b7dd8';
  const menu = document.createElement('div');
  menu.style.cssText = 'display:none;position:absolute;top:34px;left:0;background:#fff;border-radius:10px;' +
    'box-shadow:0 4px 16px rgba(0,0,0,.25);padding:8px;flex-direction:column;gap:6px';
  menuBtn.onclick = () => { menu.style.display = menu.style.display === 'none' ? 'flex' : 'none'; };
  const wrap = document.createElement('div');
  wrap.style.cssText = 'position:relative';
  wrap.appendChild(menuBtn); wrap.appendChild(menu); jobs.appendChild(wrap);
  const NAMES = __JOB_ACT_NAMES__, KIND_NAMES = __JOB_KIND_NAMES__;
  for (const [kind, acts] of [['金矿', 'mb'], ['兵工厂', 'mb'], ['造船厂', 'mb'], ['战车', 'm'], ['船', 'm'], ['all', 't']]) {
    const row = document.createElement('div');
    row.style.cssText = 'display:flex;gap:6px;align-items:center';
    const name = document.createElement('span');
    name.textContent = KIND_NAMES[kind] || kind;
    name.style.cssText = 'font:bold 13px sans-serif;color:#333;width:48px';
    row.appendChild(name);
    for (const act of ['merge', 'build', 'train']) {
      if (!acts.includes(act[0])) continue;
      const j = document.createElement('button');
      j.textContent = NAMES[act];
      j.style.cssText = 'padding:5px 10px;border:0;border-radius:12px;font:bold 13px sans-serif;color:#fff;' +
        'cursor:pointer;white-space:nowrap;background:' + (act === 'merge' ? '#3b7dd8' : '#7a4fd0');
      j.onclick = () => {
        menu.style.display = 'none';
        if (window.__twbotJobNow || localStorage.twbot_job) {     // one job at a time: a second click is ignored
          status.textContent = '已有任务，等它做完再点';
          return;
        }
        localStorage.twbot_job = act + ':' + kind; paint();
      };
      row.appendChild(j);
    }
    menu.appendChild(row);
  }
  jobs.appendChild(status);
  // a red 停止 button while a job runs; a green banner for a few seconds when one ends (no alert(): it would
  // block the page and the bot with it)
  const stop = document.createElement('button');
  stop.textContent = '停止';
  stop.style.cssText = 'display:none;padding:6px 12px;border:0;border-radius:14px;font:bold 13px sans-serif;' +
    'color:#fff;cursor:pointer;background:#d33';
  stop.onclick = () => { localStorage.twbot_job_stop = '1'; stop.textContent = '停止中…'; };
  jobs.appendChild(stop);
  const label = j => { const [a, k] = j.split(':'); return (NAMES[a] || a) + (KIND_NAMES[k] || k); };
  const paintJob = () => {
    const now = window.__twbotJobNow, queued = localStorage.twbot_job, done = window.__twbotJobDone;
    stop.style.display = now ? '' : 'none';
    if (!now) stop.textContent = '停止';
    status.style.color = '#333';
    if (now) status.textContent = '执行中：' + label(now);
    else if (queued) status.textContent = '排队：' + label(queued);
    else if (done && Date.now() - done.t < 15000) {
      status.textContent = done.result + '：' + label(done.job); status.style.color = done.ok ? '#1a8f3a' : '#c33';
    } else status.textContent = '';
  };
  const add = () => { if (document.body) { document.body.appendChild(b); document.body.appendChild(jobs); paint(); paintJob();
    setInterval(paint, 2000); setInterval(paintJob, 1000); } else setTimeout(add, 500); };
  add();
})();
""".replace("__JOB_ACT_NAMES__", json.dumps(JOB_ACT_NAMES, ensure_ascii=False)) \
    .replace("__JOB_KIND_NAMES__", json.dumps(JOB_KIND_NAMES, ensure_ascii=False))


class Bot:
    def __init__(self):
        self.p = Page()
        self.job, self.job_stop = "", False   # job requested from the page buttons, see run_job
        self.install_button()
        self.deadline = None
        self.cooldown = {}          # template file -> time until which we do not try to merge it
        self._thumb = None
        self._same = 0
        self._clicked = False

    def fix_viewport(self):
        # every coordinate in this bot is for a 1600x829 page: hold the page at that size whatever the window is
        self.p.call("Emulation.setDeviceMetricsOverride", width=PAGE_W, height=PAGE_H, deviceScaleFactor=0,
                    mobile=False)
        time.sleep(1)

    def install_button(self):
        self.fix_viewport()
        try:
            self.p.call("Page.addScriptToEvaluateOnNewDocument", source=BUTTON_JS)
            self.p.call("Runtime.evaluate", expression=BUTTON_JS)
        except Exception as e:
            log(f"button install failed: {e!r}")

    def browser_paused(self):
        """Heartbeat for the in-page button; returns True when paused from the button.
        A resume click in the page also clears a ./tw pause file."""
        r = self.p.call("Runtime.evaluate", returnByValue=True, expression=(
            "(window.__twbotBtn8 || eval(%s), window.__twbotBeat = Date.now(), window.__twbotFilePause = %s,"
            " [localStorage.twbot_pause === '1', localStorage.twbot_resume || '', localStorage.twbot_job || '',"
            "  localStorage.twbot_job_stop === '1', innerWidth])"
            % (json.dumps(BUTTON_JS), "true" if os.path.exists(PAUSE) else "false")))
        paused, resume, self.job, self.job_stop, width = \
            r.get("result", {}).get("value") or [False, "", "", False, PAGE_W]
        if width != PAGE_W:             # another DevTools client dropped our size override: put it back
            self.fix_viewport()
        if resume and resume != getattr(self, "_resume_seen", resume):
            if os.path.exists(PAUSE):
                os.remove(PAUSE)
                log("resumed from the page button")
        self._resume_seen = resume
        return bool(paused)

    def check(self):
        paused = self.browser_paused()
        if getattr(self, "in_job", False):
            if self.job_stop:               # the red 停止 button next to the job buttons
                raise Paused()
            return                          # a job runs whether the cycle is paused or not
        if self.job:
            raise JobRequested()
        if paused or os.path.exists(PAUSE):
            raise Paused()

    def run_job(self):
        """A job from the page buttons. It runs even while the cycle is paused and leaves the pause state as it was."""
        import tools
        job = self.job
        js = lambda e: self.p.call("Runtime.evaluate", expression=e, returnByValue=True)
        js("localStorage.removeItem('twbot_job'); localStorage.removeItem('twbot_job_stop');"
           " window.__twbotJobNow = %s" % json.dumps(job))
        self.in_job, self.job = True, ""
        self.deadline, self.stuck_off = None, True
        result = "完成"
        try:
            tools.run(self, job)
        except Paused:
            log(f"tools: {job} stopped from the page")
            result = "已停止"
        except Exception as e:
            log(f"tools: {job} failed: {e!r}")
            result = "出错"
        finally:
            self.in_job, self.stuck_off = False, False
            msg = f"{result}：{job_label(job)}"
            js("window.__twbotJobNow = ''; localStorage.removeItem('twbot_job_stop');"
               " window.__twbotJobDone = {t: Date.now(), ok: %s, result: %s, job: %s}"
               % ("true" if result == "完成" else "false", json.dumps(result), json.dumps(job)))
            os.system("osascript -e %s >/dev/null 2>&1 &" % json.dumps(
                f'display notification "{msg}" with title "Top War 建筑工具"', ensure_ascii=False).replace("$", ""))

    def shot(self):
        img = self.p.screenshot()
        th = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (160, 90)).astype(int)
        if self._clicked and self._thumb is not None and not getattr(self, "stuck_off", False):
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

    # windows and the world map are read from the game's scene, see scene.py
    def at_base(self, img=None):
        import scene
        return scene.at_base(self)

    def close_popups(self):
        import scene
        return scene.close_popups(self)

    def to_base(self):
        self.close_popups()

    def title(self, img=None):
        img = self.shot() if img is None else img
        return "".join(t for t, _, _ in text(img, (640, 65, 960, 112)))

    def collect(self):
        """One tap on the coin bank's bubble collects every mine. Mines are never tapped: that selects them."""
        bank = find3(self.shot(), T["bank"], 0.75)
        if not bank:
            return log("collect: coin bank not on screen")
        x, y, _ = bank[0]
        self.click(int(x - 3 * LAST_SCALE), int(y - 110 * LAST_SCALE), wait=1.5)
        log("collected via bank")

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
        if not self.at_base():
            return log(f"build {kind}: not at base")
        self.click(625, 800, wait=2)
        # a paid offer left open would take the card click on its buy button: only go on if the panel is up
        if not any("金矿" in t for t, _, _ in text(self.shot(), (560, 600, 1060, 829))):
            log(f"build {kind}: build panel did not open")
            return self.close_popups()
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

    def build_both(self, n=4):
        self.close_popups()
        self.build_merge("金矿", n)              # factories: the player places them by hand

    @staticmethod
    def map_shift(a, b):
        """Camera pan between two shots, from phase correlation of the playfield (HUD and build panel cut off)."""
        ga, gb = (cv2.cvtColor(i, cv2.COLOR_BGR2GRAY)[70:640, 100:1500].astype(np.float32) for i in (a, b))
        (dx, dy), _ = cv2.phaseCorrelate(ga, gb)
        return dx, dy

    def build_merge(self, kind, n=4):
        """Build n of a kind and merge them in pairs (1+2, 3+4, then the two results). New buildings are all the
        same level, so no level templates are needed: each one's spot is taken from its placement ghost and
        moved along with every camera pan."""
        time.sleep(1.5)                      # coin pop-ups from collect fade out
        if not self.close_popups():
            return log(f"build {kind}: not at base")
        self.click(625, 800, wait=2)
        # a paid offer left open would take the card click on its buy button: only go on if the panel is up
        if not any("金矿" in t for t, _, _ in text(self.shot(), (560, 600, 1060, 829))):
            log(f"build {kind}: build panel did not open")
            return self.close_popups()
        self.click(self.BUILD_CARDS[kind], 720, wait=1.5)
        btn = [(x, y) for t, x, y in text(self.shot(), (560, 600, 1060, 829)) if "点击建造" in t]
        if not btn:
            log(f"build {kind}: no 点击建造")
            return self.close_build()
        self.click(*btn[0], wait=2)
        spots = []
        img = self.shot()
        for _ in range(n):
            msgs = "".join(t for t, _, _ in text(img, (500, 200, 1100, 320)))
            if "探索" in msgs or "不足" in msgs or "上限" in msgs:
                log(f"build {kind} stop: {msgs}")
                break
            ok = find3(img, T["ok"], 0.8)
            if not ok:
                break
            ox, oy, _ = ok[0]
            s = LAST_SCALE / 0.9                     # offsets measured at scale 0.9
            spots.append((ox - 33 * s, oy - 58 * s))  # ghost sits up-left of its ✓ button
            if os.environ.get("TW_DEBUG"):
                cv2.imwrite(os.path.join(os.environ["TW_DEBUG"], f"place_{len(spots)}.png"), img)
            self.click(ox, oy, wait=2)
            new = self.shot()
            dx, dy = self.map_shift(img, new)
            spots = [(x + dx, y + dy) for x, y in spots]
            img = new
        log(f"built {len(spots)} {kind}")
        self.close_build()
        new = self.shot()
        dx, dy = self.map_shift(img, new)
        spots = [(int(x + dx), int(y + dy)) for x, y in spots]
        merged = 0
        for a, b in ((0, 1), (2, 3), (1, 3)):
            if b >= len(spots):
                break
            (ax, ay), (bx, by) = spots[a], spots[b]
            if not (on_map(ax, ay) and on_map(bx, by)):
                log(f"build {kind}: spot off screen {spots[a]} {spots[b]}")
                break
            before = self.shot()
            if os.environ.get("TW_DEBUG"):
                dbg = before.copy()
                for k, (x, y) in enumerate(spots):
                    cv2.circle(dbg, (int(x), int(y)), 12, (0, 0, 255), 3)
                    cv2.putText(dbg, str(k), (int(x) + 14, int(y)), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
                cv2.imwrite(os.path.join(os.environ["TW_DEBUG"], f"merge_{a}{b}.png"), dbg)
            self.slow_drag((ax, ay), (bx, by))
            time.sleep(2)
            toast = "".join(w for w, _, _ in text(self.shot(), (450, 180, 1150, 340)))
            if any(k in toast for k in ("科技", "解锁", "上限", "最高")):
                log(f"build {kind}: merge capped: {toast}")
                break
            self.close_popups()
            dx, dy = self.map_shift(before, self.shot())
            spots = [(int(x + dx), int(y + dy)) for x, y in spots]
            merged += 1
        log(f"build {kind}: merged {merged} pairs")
        return merged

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
        hit = [(x, y) for x, y, _ in find_flask(self.shot(), 0.75)]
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
            hits = find_flask(img, 0.68)
            if not hits:
                return
            if 1.2 <= LAST_SCALE <= 1.45:
                return
            dy = -120 if LAST_SCALE < 1.2 else 120
            x, y = hits[0][0], hits[0][1]
            self.p.call("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=0, deltaY=dy)
            time.sleep(1.0)

    def find_hq(self):
        """Flask bubble somewhere on screen; if not, pan in a spiral around the current view to find it."""
        for dx, dy in ((0, 0), (-400, -280), (400, 0), (400, 0), (0, 280), (-400, 0), (-400, 0),
                       (0, 280), (400, 0), (400, 0)):
            if dx or dy:
                sx, sy = (1350 if dx < 0 else 950), (600 if dy < 0 else 300)
                self.slow_drag((sx, sy), (sx + dx, sy + dy))
                time.sleep(1.2)
            if find_flask(self.shot(), 0.68):
                return True
        log("ERROR recenter: HQ not found after panning around")
        return False

    def recenter(self, target=(1100, 600)):   # HQ right of centre so the coin bank (up-left of it) is on screen
        """Pan so the HQ flask bubble sits at target; the camera drifts after task claims."""
        if not self.find_hq():
            return False
        self.zoom_fix()
        for _ in range(4):
            hit = [(x, y) for x, y, _ in find_flask(self.shot(), 0.68)]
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

    def label_at(self, pt):
        """Tap a unit or building and read the name (and level) label the game shows on it."""
        self.click(*pt, wait=1.0)
        words = text(self.shot(), (pt[0] - 130, pt[1] - 60, pt[0] + 130, pt[1] + 40), scale=2)
        words = [(t, x, y) for t, x, y in words if re.search(r"[\u4e00-\u9fff]", t)]
        if not words:
            return ""
        name = min((w for w in words if not re.fullmatch(r"\d+级", w[0])),
                   key=lambda w: abs(w[1] - pt[0]) + abs(w[2] - pt[1]), default=("", 0, 0))[0]
        level = next((t for t, x, y in words if re.fullmatch(r"\d+级", t)), "")
        return name + level

    BUILDING_NAMES = ("兵工厂", "金矿", "造船厂", "飞机厂")

    def unit_key(self, pt):
        label = self.label_at(pt)
        name = re.sub(r"\d+级$", "", label)
        if not name:
            return ""
        # troops: every level has its own name; buildings share a name, so the level is part of the key
        return label if any(n in name for n in self.BUILDING_NAMES) else name

    def merge_verified(self, max_merges=25, patch=26):
        """Tap every lookalike candidate, read its name, merge any two with the same name."""
        from pairs import find_pairs
        done = 0
        for _ in range(4):
            pts = []
            for _, a, b in find_pairs(self.shot(), on_map, patch=patch, thr=0.85):
                for p in (a, b):
                    if all(abs(p[0] - q[0]) > 22 or abs(p[1] - q[1]) > 22 for q in pts):
                        pts.append(p)
            groups = {}
            for p in pts[:40]:
                k = self.unit_key(p)
                if k:
                    groups.setdefault(k, []).append(p)
            merged = 0
            for k, ps in groups.items():
                while len(ps) >= 2 and done < max_merges:
                    a = ps.pop()
                    b = min(ps, key=lambda q: (q[0] - a[0]) ** 2 + (q[1] - a[1]) ** 2)
                    ps.remove(b)
                    self.click(*a, wait=0.6)
                    self.slow_drag(a, b)
                    time.sleep(1.5)
                    log(f"merge {k} {a}->{b}")
                    merged += 1
                    done += 1
            self.close_popups()
            if not merged:
                break
        return done

    # ---- troops by name: tpl_n_<name>.png, cut and searched at the recenter() zoom ----
    NOT_TROOP = ("厂", "矿", "所", "部", "站", "塔", "中心", "馆", "车间", "仓", "雷达", "港", "营", "基地")
    TROOP_TPL = 28

    def troop_templates(self):
        out = {}
        for f in sorted(os.listdir(D)):
            if f.startswith("tpl_n_") and f.endswith(".png"):
                out[f[6:-4]] = cv2.imread(os.path.join(D, f))
        return out

    def known_troops(self, img, tpls=None):
        """name -> [(x, y)] for every troop a name template finds on screen."""
        tpls = tpls if tpls is not None else self.troop_templates()
        hits, taken = {}, []
        for name, t in tpls.items():
            for x, y, sc in find1(img, t, 0.86):
                if on_map(x, y) and all(abs(x - a) > 14 or abs(y - b) > 14 for a, b in taken):
                    hits.setdefault(name, []).append((x, y))
                    taken.append((x, y))
        return hits

    def learn_troops(self, max_taps=120):
        """Pre-pass: tap every unknown object on the base, read its name, save a template per troop name.
        Taps on empty ground change nothing on screen, so the stuck detector is off here."""
        from pairs import grass_mask, bare_mask
        self.recenter()
        img = self.shot()
        tpls = self.troop_templates()
        known = [p for ps in self.known_troops(img, tpls).values() for p in ps]
        sat = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[:, :, 1]
        # objects: not grass, not sand or sea, and not the white fog over unexplored land (tapping it pops 请先探索)
        g = grass_mask(img)
        near_grass = cv2.dilate(g, np.ones((41, 41), np.uint8))   # the base is the green island; skip desert decor
        obj = ((g == 0) & (bare_mask(img) == 0) & (sat > 60) & (near_grass > 0)).astype(np.uint8)
        h = self.TROOP_TPL // 2
        pts = [(x, y) for y in range(170, 790, 22) for x in range(30, 1490, 22)
               if on_map(x, y) and obj[y - 8:y + 8, x - 8:x + 8].mean() > 0.4
               and all(abs(x - a) > 16 or abs(y - b) > 16 for a, b in known)]
        learned, taps, skip = 0, 0, []
        self.stuck_off = True                # empty-ground taps are expected here
        for x, y in pts:
            if taps >= max_taps:
                break
            if any(abs(x - a) < 20 and abs(y - b) < 20 for a, b in skip):
                continue
            taps += 1
            label = self.label_at((x, y))
            skip.append((x, y))
            if any("探索" in t for t, _, _ in text(self.shot(), (500, 180, 1300, 260))):
                self.close_popups()
                continue
            # a real unit label is a name plus a level, e.g. 全地形装甲车16级; anything else is OCR noise
            if not re.fullmatch(r"[\u4e00-\u9fff]{2,10}\d+级", label):
                continue
            name = re.sub(r"\d+级$", "", label)
            if any(n in name for n in self.NOT_TROOP) or name in tpls:
                continue
            crop = img[y - h:y + h, x - h:x + h]
            if crop.shape[:2] != (2 * h, 2 * h):
                continue
            cv2.imwrite(os.path.join(D, f"tpl_n_{name}.png"), crop)
            tpls[name] = crop
            learned += 1
            log(f"learned troop {name} at {(x, y)}")
        self.stuck_off = False
        self.close_popups()
        log(f"learn troops: {taps} taps, {learned} new names, {len(tpls)} known")

    def merge_troops(self, max_merges=30):
        """Merge any two troops a name template finds, nearest pair first, until none is left."""
        self.recenter()
        done, failed = 0, []
        while done < max_merges:
            hits = self.known_troops(self.shot())
            pair = None
            for name, ps in hits.items():
                ps = [p for p in ps if all(abs(p[0] - a) > 10 or abs(p[1] - b) > 10 for a, b in failed)]
                for i, a in enumerate(ps):
                    for b in ps[i + 1:]:
                        d = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
                        if pair is None or d < pair[0]:
                            pair = (d, name, a, b)
            if not pair:
                break
            _, name, a, b = pair
            self.click(*a, wait=0.6)
            self.slow_drag(a, b)
            time.sleep(1.2)
            toast = "".join(w for w, _, _ in text(self.shot(), (450, 180, 1150, 340)))
            self.close_popups()
            after = self.known_troops(self.shot()).get(name, [])
            if any(abs(p[0] - a[0]) < 10 and abs(p[1] - a[1]) < 10 for p in after):
                failed.append(a)
                log(f"merge {name} {a}->{b} did not merge {toast[:30]}")
                continue
            log(f"merge {name} {a}->{b}")
            done += 1
        return done

    def building_candidates(self, img):
        """Mines (yellow coin bubble above them), idle factories (Z bubble) and any known building template."""
        c = []

        def add(x, y):
            if on_map(x, y) and all(abs(x - a) > 40 or abs(y - b) > 40 for a, b in c):
                c.append((x, y))
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        coin = ((hsv[:, :, 0] >= 18) & (hsv[:, :, 0] <= 32) & (hsv[:, :, 1] > 150) & (hsv[:, :, 2] > 200)).astype(np.uint8)
        _, _, st, cen = cv2.connectedComponentsWithStats(coin)
        for (x, y, w, h, a), (cx, cy) in zip(st[1:], cen[1:]):
            if 12 <= w <= 30 and 12 <= h <= 30 and a > 80 and abs(w - h) < 8:
                add(int(cx), int(cy) + 37)
        for x, y, _ in find3(img, cv2.imread(os.path.join(D, "tpl_z.png")), 0.7, gap=30):
            add(x, y + 30)
        for f in sorted(os.listdir(D)):
            if f.startswith(("tpl_fac_", "tpl_mine_")) and f.endswith(".png"):
                for x, y, _ in find1(img, cv2.imread(os.path.join(D, f)), 0.8, gap=40):
                    add(x, y)
        return c

    def merge_buildings(self, passes=4):
        """Tap every factory and mine, read 兵工厂N级 / 金矿N级, merge any two of the same level; repeat."""
        done = 0
        for _ in range(passes):
            self.recenter()
            img = self.shot()
            groups = {}
            for p in self.building_candidates(img)[:40]:
                m = re.search(r"(兵工厂|金矿)(\d+)级", self.label_at(p))
                if not m:
                    continue
                groups.setdefault(m.group(0), []).append(p)
                tpl = os.path.join(D, f"tpl_fac_{m.group(2)}.png")
                if m.group(1) == "兵工厂" and not os.path.exists(tpl):
                    crop = img[p[1] - 30:p[1] + 30, p[0] - 30:p[0] + 30]
                    if crop.shape[:2] == (60, 60):
                        cv2.imwrite(tpl, crop)
                        log(f"learned factory template lv{m.group(2)}")
            self.close_popups()
            merged = 0
            for key, ps in sorted(groups.items()):
                while len(ps) >= 2:
                    a = ps.pop()
                    b = min(ps, key=lambda q: (q[0] - a[0]) ** 2 + (q[1] - a[1]) ** 2)
                    ps.remove(b)
                    self.click(*a, wait=0.6)
                    self.slow_drag(a, b)
                    time.sleep(1.5)
                    self.close_popups()
                    log(f"merge {key} {a}->{b}")
                    merged += 1
            log(f"merge buildings pass: {sum(len(v) for v in groups.values())} left unpaired, {merged} merged, "
                f"levels {sorted(groups)}")
            done += merged
            if not merged:
                break
        return done

    def troops_until_max(self, rounds=6):
        """Train on every idle factory, merge troops, repeat until a round merges nothing."""
        for i in range(rounds):
            self.deadline = time.time() + STEP_SECONDS
            self.recenter()
            self.train()
            time.sleep(12)                    # a unit takes about 10s
            self.learn_troops(max_taps=40)
            n = self.merge_troops() or 0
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

    def merge_units(self, max_merges=20, only=None):
        """Units and other buildings: tpl_u_*.png; any template with 2+ copies on screen gets a pair merged."""
        done, failed = 0, []
        for _ in range(max_merges):
            img = self.shot()
            tfiles = only or sorted(f for f in os.listdir(D) if f.startswith("tpl_u_") and f.endswith(".png"))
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

    def train_all(self):
        import tools
        tools.train_all(self)

    def merge_factories(self):
        self.merge_units(only=["tpl_u_factory.png", "tpl_fac_15.png"])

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
        import scene
        if not scene.close_popups(self):
            return
        # rewards, plus queueing troops in idle factories and shipyards; building and merging run from the page menu.
        # Every step reads the game's scene (scene.py), nothing is recognised from screenshots.
        for name, fn in (("collect", scene.collect), ("tasks", scene.claim_tasks), ("radar", scene.radar),
                         ("red dots", scene.red_dot_sweep), ("hero recruit", scene.hero_recruit),
                         ("bag", scene.use_bag_items), ("alliance", scene.alliance), ("mail", scene.mail),
                         ("train", lambda b: b.train_all())):
            self.run_step(name, lambda f=fn: f(self))


if __name__ == "__main__":
    import sys
    once = "--once" in sys.argv
    bot = None
    while True:
        try:
            bot = bot or Bot()
            paused = bot.browser_paused() or os.path.exists(PAUSE)
            if bot.job:
                bot.run_job()
                continue
            if paused:
                time.sleep(3)
                continue
            bot.cycle()
        except JobRequested:
            continue
        except Paused:
            log("paused")
            continue
        except Exception as e:
            log(f"error: {e!r}")
            bot = None              # reconnect next round (Chrome restarted, tab reloaded)
            time.sleep(10)
        if once:
            break
        time.sleep(5)
        try:
            if bot:
                bot.browser_paused()
        except Exception:
            bot = None
