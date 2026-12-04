"""Building jobs started from the page buttons. Buildings are read from the game's own scene data (game.js):
kind, level and screen spot, so nothing here depends on recognising pictures."""
import json
import os
import time

import bot
import scene
from bot import D, log

KINDS = {"金矿": 1700, "兵工厂": 1040, "造船厂": 1100,    # building_minju / building_bingying / building_haijun
         "战车": "army101", "船": "army201"}             # troops: new_pawn1_* / HaiJun_*
BUILDABLE = [k for k, g in KINDS.items() if isinstance(g, int)]     # the buildings: each has a build panel card
GAME_JS = open(os.path.join(D, "game.js")).read()


def all_buildings(b):
    r = b.p.call("Runtime.evaluate", expression=GAME_JS, returnByValue=True)
    return json.loads(r["result"]["value"])


def buildings(b, kind):
    return [i for i in all_buildings(b) if i["group"] == KINDS[kind]]


SURE_JS = """(name => {
  const n = cc.find('Canvas/HomePropertyItem/BaseNode/ItemFunctionTile/BtnNode/' + name);
  if (!n || !n.activeInHierarchy || !cc.Camera.main) return null;
  const cam = cc.Camera.main, cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = n.convertToWorldSpaceAR(cc.v2(0, 0));
  const r = cc.game.canvas.getBoundingClientRect(), k = cam.zoomRatio * r.height / cc.view.getDesignResolutionSize().height;
  return [r.left + r.width / 2 + (w.x - cw.x) * k, r.top + r.height / 2 - (w.y - cw.y) * k];
})"""


def sure_button(b, name="BtnSure"):
    """Screen spot of the placement ✓ (or ✗ with BtnCancle) while a building is being placed; else None."""
    v = b.p.call("Runtime.evaluate", expression=f"{SURE_JS}('{name}')", returnByValue=True)["result"].get("value")
    return (int(v[0]), int(v[1])) if v else None


def close_build(b):
    """Cancel a placement still in progress, then close the build panel."""
    x = sure_button(b, "BtnCancle")
    if x:
        b.click(*x, wait=0.5)
    b.close_popups()


def pt(i):
    return int(i["x"]), int(i["y"])


def find(b, kind, bid):
    return next((j for j in buildings(b, kind) if j["id"] == bid), None)


def refind(b, kind, a, t):
    """a and t re-read from one scene read, by id; None for one that is gone."""
    now = {}
    for j in buildings(b, kind):
        now.setdefault(j["id"], j)
    return now.get(a["id"]), now.get(t["id"])


def pan_pair_into_view(b, kind, a, t):
    """Pan so the midpoint of a and t sits mid-screen; both re-read afterwards (None if either is gone)."""
    for _ in range(4):
        a, t = find(b, kind, a["id"]), find(b, kind, t["id"])
        if not (a and t):
            return None, None
        if fits(a, t):
            return a, t
        mx, my = (a["x"] + t["x"]) / 2, (a["y"] + t["y"]) / 2
        dx, dy = max(-500, min(500, 800 - mx)), max(-280, min(280, 400 - my))
        if not scene.drag_map(b, dx, dy):
            return None, None
        time.sleep(0.4)
    return None, None


UI_JS = """((name, nx, ny) => {
  // every building has its own BtnLayout under BuildingUINode: take the visible <name> closest to the building
  const ui = cc.find('Canvas/HomeMap/BuildingUINode');
  if (!ui || !cc.Camera.main) return null;
  const cam = cc.Camera.main, cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
  const r = cc.game.canvas.getBoundingClientRect(), k = cam.zoomRatio * r.height / cc.view.getDesignResolutionSize().height;
  let best = null, bd = 1e9;
  for (const lay of ui.children) {
    const n = lay.getChildByName(name);
    if (!n || !n.activeInHierarchy) continue;
    const w = n.convertToWorldSpaceAR(cc.v2(0, 0));
    const x = r.left + r.width / 2 + (w.x - cw.x) * k, y = r.top + r.height / 2 - (w.y - cw.y) * k;
    const d = (x - nx) ** 2 + (y - ny) ** 2;
    if (d < bd) { bd = d; best = [x, y]; }
  }
  return best && bd < 150 * 150 ? best : null;
})"""


def ui_button(b, name, near):
    """Screen spot of the <name> button over the building at near (BuildingUINode/*/<name>), from the scene."""
    expr = f"{UI_JS}({json.dumps(name)}, {near[0]}, {near[1]})"
    v = b.p.call("Runtime.evaluate", expression=expr, returnByValue=True)["result"].get("value")
    return (int(v[0]), int(v[1])) if v else None


def train_all(b, presses=4):
    """Queue troops in every idle 兵工厂 and 造船厂: tap it, then its train button (ProductingNode, paid with gold).
    VipArmyNode next to it is the paid 新兵增援权益 offer and is never pressed."""
    made = 0
    for kind in ("兵工厂", "造船厂"):
        for f in [i for i in buildings(b, kind) if i["idle"]]:
            b.close_popups()
            f, _ = pan_pair_into_view(b, kind, f, f)
            if not f:
                continue
            btn = None
            for _ in range(2):              # a tap on an already selected building deselects it
                b.click(int(f["x"]) + 3, int(f["y"]) + 15, wait=1.0)
                # ProductingNode is the train button; VipArmyNode beside it is the paid offer
                btn = ui_button(b, "ProductingNode", (f["x"], f["y"]))
                if btn:
                    break
            if not btn:
                log(f"tools: train {kind} lv{f['level']}: no produce button")
                continue
            for _ in range(presses):
                b.click(*btn, wait=0.6)
            made += 1
            b.close_popups()
    log(f"tools: train: {made} buildings queued")


def drag(b, a, c):
    """A quicker drag than Bot.slow_drag: a short hold picks the unit (or the map) up, then a few moves."""
    b.check()
    call = b.p.call
    call("Input.dispatchMouseEvent", type="mouseMoved", x=a[0], y=a[1])
    call("Input.dispatchMouseEvent", type="mousePressed", x=a[0], y=a[1], button="left", clickCount=1)
    time.sleep(0.15)
    for k in range(1, 9):
        call("Input.dispatchMouseEvent", type="mouseMoved", x=a[0] + (c[0] - a[0]) * k / 8,
             y=a[1] + (c[1] - a[1]) * k / 8, button="left", buttons=1)
        time.sleep(0.015)
    time.sleep(0.12)
    call("Input.dispatchMouseEvent", type="mouseReleased", x=c[0], y=c[1], button="left", clickCount=1)


def bare_spot(b):
    """A point on open ground: no building, troop or map button near it."""
    everything = all_buildings(b) + scene.buttons(b, "map")
    return next(((sx, sy) for sx in range(300, 1300, 40) for sy in range(200, 620, 30)
                 if bot.on_map(sx, sy) and all(abs(sx - j["x"]) > 70 or abs(sy - j["y"]) > 55 for j in everything)), None)


def clear_point(b, i):
    """A point on unit i at least 32 px from every map button; None if the unit is covered. Troops are small, so
    their points stay close to the centre."""
    buttons = scene.buttons(b, "map")
    r = 8 if str(i["group"]).startswith("army") else 18
    for dx, dy in ((0, 0), (0, -r), (-r, -r // 2), (r, -r // 2), (0, r), (-r, r // 2), (r, r // 2)):
        x, y = int(i["x"] + dx), int(i["y"] + dy)
        if all(abs(x - j["x"]) > 32 or abs(y - j["y"]) > 32 for j in buttons):
            return x, y
    return None


def walk_closer(b, kind, a, t, hops=6):
    """Two units too far apart for one screen: drag a towards t in hops, each onto open ground (or sea) up to
    ~450 px along the way, until both fit on screen. Both re-read, or (None, None)."""
    for _ in range(hops):
        a, t = refind(b, kind, a, t)
        if not (a and t):
            return None, None
        if fits(a, t):
            return a, t
        if not pan_pair_into_view(b, kind, a, a)[0]:     # centre a
            return None, None
        a, t = refind(b, kind, a, t)
        dx, dy = t["x"] - a["x"], t["y"] - a["y"]
        dist = (dx * dx + dy * dy) ** 0.5 or 1
        step = min(450, dist - 60)
        gx, gy = a["x"] + dx / dist * step, a["y"] + dy / dist * step
        others = [j for j in all_buildings(b) if j["id"] != a["id"]] + scene.buttons(b, "map")
        spots = sorted(((sx, sy) for sx in range(int(gx) - 120, int(gx) + 121, 20)
                        for sy in range(int(gy) - 90, int(gy) + 91, 15)
                        if bot.on_map(sx, sy) and 150 < sx < 1450 and 130 < sy < 670
                        and all(abs(sx - j["x"]) > 45 or abs(sy - j["y"]) > 35 for j in others)),
                       key=lambda p: (p[0] - gx) ** 2 + (p[1] - gy) ** 2)
        grab = clear_point(b, a)
        if not spots or not grab:
            return None, None
        before = a["pos"]
        drag(b, grab, spots[0])
        time.sleep(0.4)
        a2 = find(b, kind, a["id"])
        if not a2 or a2["pos"] == before:   # the game refused the spot
            return None, None
    return None, None


def fits(a, t):
    return all(bot.on_map(*pt(i)) and 120 < i["x"] < 1480 and 120 < i["y"] < 660 for i in (a, t))


def merge_pair(b, kind, a, t):
    """Drag a onto t (same kind and level). "ok" when the game made one building a level higher; otherwise "far",
    ("covered", ids), "away", "capped" (the game named a level cap) or "failed"."""
    b.close_popups()
    lv = t["level"]
    a2, t2 = pan_pair_into_view(b, kind, a, t)
    if not (a2 and t2):
        a2, t2 = walk_closer(b, kind, a, t)
    a, t = a2, t2
    if not (a and t):
        log(f"tools: {kind} lv{lv} pair could not be brought on screen")
        return "far"
    # a building shows round buttons (train, a paid offer, the radar) over its neighbours: grab and drop at a point
    # of the unit clear of them. A tap on open ground first clears a selection; still covered = skip the unit
    for attempt in range(2):
        grab, drop = clear_point(b, a), clear_point(b, t)
        if grab and drop:
            break
        if attempt:
            ids = {j["id"] for j, p in ((a, grab), (t, drop)) if not p}
            log(f"tools: {kind} lv{lv} covered by a building's button")
            return "covered", ids
        spot = bare_spot(b)
        if spot:
            b.click(*spot, wait=0.4)
        a, t = refind(b, kind, a, t)
        if not (a and t):
            return "failed"
    drag(b, grab, drop)
    toast = ""
    for _ in range(16):                 # poll: the data changes as soon as the game accepts the merge
        time.sleep(0.25)
        # a toast, or the merge-cap window (合成等级上限 + 获取道具: never press it)
        tip = scene.tips(b)
        if any(k in tip for k in ("合成升级", "单位升级", "上限")):
            toast = tip
            break
        everything = all_buildings(b)
        if not everything:                  # left the home island (world map, a battle): nothing can be judged
            log(f"tools: {kind}: not on the home island any more")
            return "away"
        after = {j["id"]: j for j in everything if j["group"] == KINDS[kind]}
        # the game may keep either id for the merged building
        if a["id"] not in after or t["id"] not in after or \
                lv + 1 in (after.get(a["id"], {}).get("level"), after.get(t["id"], {}).get("level")):
            return "ok"
    log(f"tools: {kind} lv{lv} did not merge: {toast}")
    return "capped" if toast else "failed"


CAPS = os.path.join(D, "merge_caps.json")      # {kind: lowest level the game refused to merge}


def load_caps():
    try:
        return json.load(open(CAPS))
    except (OSError, ValueError):
        return {}


def plan_pairs(same, failed):
    """Disjoint pairs of one level, closest first, so both of a pair fit on one screen (ships spread over the sea).
    The lower one of a pair is dragged onto the upper one; pairs that failed once are left out."""
    cand = sorted(((x, y) for x in same for y in same
                   if (x["y"], x["x"]) > (y["y"], y["x"]) and (x["id"], y["id"]) not in failed),
                  key=lambda p: (p[0]["x"] - p[1]["x"]) ** 2 + (p[0]["y"] - p[1]["y"]) ** 2)
    used, out = set(), []
    for x, y in cand:
        if x["id"] not in used and y["id"] not in used:
            used |= {x["id"], y["id"]}
            out.append((x, y))
    return out


def merge_kind(b, kind, only=None, limit=60):
    """Merge equal levels of a kind in pairs, highest level first, the top-most one as target, until no pair is left or the game
    refuses a level (tech cap). only: restrict to these building ids (the freshly built ones)."""
    caps = load_caps()
    # levels from the remembered cap up are skipped; the cap level itself is tried once per run, since a tech
    # upgrade between runs raises it
    cap, probed = caps.get(kind), False
    if cap is not None and any(i["level"] > cap for i in buildings(b, kind)):
        cap = None                      # a unit above the cap exists: tech went up since it was recorded
    capped, merged, failed, fails, covered = set(), 0, set(), {}, set()

    def allowed(lv):
        return lv not in capped and (cap is None or lv < cap or (lv == cap and not probed))

    for _ in range(60):
        if merged >= limit:
            break
        items = [i for i in buildings(b, kind) if only is None or i["id"] in only]
        plan = []
        for lv in sorted(filter(allowed, {i["level"] for i in items}), reverse=True):   # highest level first
            # units under a building's buttons cannot be dragged: leave them out
            plan = plan_pairs([i for i in items if i["level"] == lv and i["id"] not in covered
                               and i.get("ready", True)], failed)
            if plan:
                break
        if not plan:
            break
        # the whole level is planned at once; each pair is re-read just before its drag (the camera moves)
        stop = False
        for a, t in plan:
            if merged >= limit:
                break
            lv = t["level"]
            res = merge_pair(b, kind, a, t)
            if isinstance(res, tuple):          # ("covered", ids): replan without them
                covered |= res[1]
                break
            if res == "away":
                stop = True
                break
            if cap is not None and lv == cap:
                probed = True
            if res == "ok":
                merged += 1
                if cap is not None and lv >= cap:   # the cap went up: find the new one
                    cap = None
                continue
            failed.add((a["id"], t["id"]))
            if res == "far":                # only this pair: other partners may be closer
                continue
            fails[lv] = fails.get(lv, 0) + 1
            b.close_popups()
            if res == "capped":
                cap = lv if cap is None else min(cap, lv)
                probed = True
                break
            if fails[lv] >= 3:
                capped.add(lv)
                break
        if stop:
            break
        if only is not None:            # the merged result keeps one of the two ids
            only &= {j["id"] for j in buildings(b, kind)}
    if cap is None:
        caps.pop(kind, None)
    else:
        caps[kind] = cap
    json.dump(caps, open(CAPS, "w"), ensure_ascii=False)
    left = sorted(i["level"] for i in buildings(b, kind) if only is None or i["id"] in only)
    log(f"tools: merge {kind}: {merged} merges, cap {cap}, now {left}")
    return merged


BUILD_JS = """(() => {
  // the build panel: cards by building group, and the 点击建造 strip once a card is chosen
  const panel = cc.find('UICanvas/PopLayer/BuildingListPanel');
  if (!panel || !panel.activeInHierarchy) return null;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const spot = n => {
    const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = n.convertToWorldSpaceAR(cc.v2(0, 0));
    const k = cam.zoomRatio * r.height / d.height;
    return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)];
  };
  const cards = {};
  for (const it of panel.getComponentsInChildren('BuildingListItem')) if (it.node.activeInHierarchy) cards[it.node.name] = spot(it.node);
  const lab = panel.getComponentsInChildren(cc.Label).find(l => l.node.activeInHierarchy && l.string === '点击建造');
  return JSON.stringify({cards, build: lab ? spot(lab.node.parent) : null});
})()"""


def build_panel(b):
    v = b.p.call("Runtime.evaluate", expression=BUILD_JS, returnByValue=True)["result"].get("value")
    return json.loads(v) if v else None


def open_card(b, kind):
    """Open the build panel and tap the kind's card, both found in the scene. False when that did not work."""
    if not b.close_popups():
        return False
    btn = scene.find(b, "hud", name="btn_Build")
    if not btn:
        return False
    b.click(btn["x"], btn["y"], wait=0.3)
    panel = None
    for _ in range(12):
        panel = build_panel(b)
        if panel:
            break
        time.sleep(0.25)
    card = panel and panel["cards"].get(str(KINDS[kind]))
    if not card:
        log(f"tools: build {kind}: build panel or card not found")
        b.close_popups()
        return False
    b.click(*card, wait=0.5)
    return True


def build_batch(b, kind, n):
    """Place n of a kind; the ids of the new buildings. Depending on the panel's state a card tap builds one
    straight away, shows 点击建造, or starts placing with a ✓ button: go by what is on screen, count by data."""
    before = {i["id"] for i in buildings(b, kind)}
    count = lambda: len({i["id"] for i in buildings(b, kind)} - before)
    stalls = 0
    while count() < n and stalls < 4:
        had = count()
        sure = sure_button(b)
        if sure:
            b.click(*sure, wait=0.3)
        else:
            panel = build_panel(b)
            if panel and panel["build"]:
                b.click(*panel["build"], wait=0.5)
            elif not open_card(b, kind):
                break
        for _ in range(12):                  # wait for the game to register it, not a fixed time
            if count() > had or (not sure and sure_button(b)):
                break
            time.sleep(0.2)
        if not (count() > had or (not sure and sure_button(b))):     # a ✓ press that placed nothing is a stall too
            stalls += 1
            msgs = scene.tips(b)
            if any(k in msgs for k in ("探索", "不足", "上限")):
                log(f"tools: build {kind} stop: {msgs}")
                break
    close_build(b)
    new = {i["id"] for i in buildings(b, kind)} - before
    log(f"tools: built {len(new)} {kind}")
    return new


def build_kind(b, kind, rounds=2, batch=4):
    """Build 4 and merge them into 1, twice, then merge the two results: 8 into 1 with at most 4 new ones on the
    ground at a time. Stops wherever the game refuses a merge (tech cap) or runs out of space."""
    results = set()
    for _ in range(rounds):
        new = build_batch(b, kind, batch)
        if not new:
            break
        merge_kind(b, kind, only=new)       # narrows new to the ids still standing
        if len(new) > 1:                    # this batch did not end as one: another batch would only add more to find
            log(f"tools: build {kind}: {len(new)} of the batch left unmerged, not building more")
            break
        results |= new
    if len(results) > 1:
        merge_kind(b, kind, only=results)


JOBS = {f"merge:{k}": (lambda b, k=k: merge_kind(b, k)) for k in KINDS}
JOBS.update({f"build:{k}": (lambda b, k=k: build_kind(b, k)) for k in BUILDABLE})
JOBS["train:all"] = train_all
JOBS.update({f"build4:{k}": (lambda b, k=k: build_kind(b, k, rounds=1)) for k in BUILDABLE})    # 4 into 1
JOBS.update({f"merge2:{k}": (lambda b, k=k: merge_kind(b, k, limit=2)) for k in KINDS})        # two merges only


def run(b, job):
    fn = JOBS.get(job)
    if not fn:
        return log(f"tools: unknown job {job}")
    log(f"tools: start {job}")
    try:
        fn(b)
    finally:
        log(f"tools: end {job}")


if __name__ == "__main__":
    import sys

    class Manual(bot.Bot):
        def __init__(self):             # no viewport override: it would be dropped for the bot when we exit
            self.p = bot.Page()
            self.job, self.job_stop, self._thumb, self._same, self._clicked = "", False, None, 0, False
            self.deadline, self.cooldown = None, {}

        def check(self):
            pass

    m = Manual()
    m.stuck_off = True
    if sys.argv[1] == "list":
        for k in KINDS:
            print(k, sorted(i["level"] for i in buildings(m, k)))
    else:
        run(m, sys.argv[1])
