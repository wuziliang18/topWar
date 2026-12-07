"""Building jobs started from the page buttons. Buildings are read from the game's own scene data (game.js):
kind, level and screen spot, so nothing here depends on recognising pictures."""
import json
import os
import time
from collections import Counter

import bot
import scene
from bot import D, log

KINDS = {"金矿": 1700, "兵工厂": 1040, "造船厂": 1100, "飞机厂": 1050,    # building_minju / bingying / haijun / feiji
         "车库": scene.STORES["车库"],                                  # stores troops and merges them inside
         "战车": "army101", "船": "army201", "飞机": "army301"}             # troops: new_pawn1_* / HaiJun_*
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


SHORTCUT_JS = """(id => {
  // a row of the 总览 side panel (1 陆军训练, 2 海军训练, 3 空军训练): its state text and its go button
  const c = cc.find('UICanvas').getComponentsInChildren('MainUiShortcutItemCell')
    .find(c => c.node.activeInHierarchy && c._data && c._data.id === id);
  if (!c) return null;
  const b = c.node.getComponentsInChildren(cc.Button).find(b => b.node !== c.node && b.node.activeInHierarchy);
  if (!b) return null;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), n = b.node;
  const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = n.convertToWorldSpaceAR(cc.v2(0, 0));
  const k = cam.zoomRatio * r.height / d.height;
  return JSON.stringify({state: c.node.getComponentsInChildren(cc.Label).map(l => l.string).join('/'),
    x: Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), y: Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)});
})"""
SHORTCUT_ROW = {"兵工厂": 1, "造船厂": 2, "飞机厂": 3}     # rows of the 总览 panel: 陆军, 海军, 空军训练


def quick_train(b, kind, level):
    """批量训练 from the 总览 side panel: one confirm fills every idle queue of a level. Only when the game offers
    exactly this level and asks for nothing paid; with every queue full the same button opens a speed-up (diamonds),
    so it is pressed only while the row says 空闲. True when confirmed."""
    if not b.close_popups():
        return False
    tab = scene.find(b, "hud", name="shortcut")
    if not tab:
        return False
    b.click(tab["x"], tab["y"], wait=1.0)
    v = b.p.call("Runtime.evaluate", expression=f"{SHORTCUT_JS}({SHORTCUT_ROW[kind]})", returnByValue=True)["result"].get("value")
    row = json.loads(v) if v else None
    if not row or "空闲" not in row["state"]:
        b.close_popups()
        return False
    b.click(row["x"], row["y"], wait=1.2)
    text = scene.tips(b)
    ok = next((i for i in scene.buttons(b, "win") if i["text"] == "确定"), None)
    if "MainUIShortcutMsgBox" not in scene.wins(b) or "批量训练" not in text or f"{level}级" not in text \
            or scene.PAID_TEXT.search(text) or not ok:
        log(f"tools: quick train {kind}: not offered for lv{level} ({text[:60]}), closing")
        cancel = next((i for i in scene.buttons(b, "win") if i["text"] == "取消"), None)
        if cancel:
            b.click(cancel["x"], cancel["y"], wait=0.5)
        b.close_popups()
        return False
    b.click(ok["x"], ok["y"], wait=1.0)
    b.close_popups()
    return True


MERGE_TECH = {"兵工厂": 311000, "造船厂": 312000, "飞机厂": 313000}     # 作战指挥所's 合成 tech: the merge cap of each
MERGE_CAP_JS = """(g => {
  // a 作战指挥所 tech's level, from the player's data (the panel need not be open)
  let D = null; for (const n of ['GameData', 'DataCenter', 'DATA']) { try { const x = __require(n); if (x.DATA) { D = x.DATA; break; } } catch (e) {} }
  const y = D && D.UserData.getScienceByGroupId(g);
  return y && y.Data ? y.Data.level : null;
})"""


def merge_cap(b, kind):
    """The level a factory kind can merge up to, or None when unreadable."""
    g = MERGE_TECH.get(kind)
    if not g:
        return None
    return b.p.call("Runtime.evaluate", expression=f"{MERGE_CAP_JS}({g})", returnByValue=True)["result"].get("value")


def train_all(b, presses=4):
    """Queue troops in the idle 兵工厂, 造船厂 and 飞机厂 of the kind's best level (a lower one trains units that never find a
    partner): 批量训练 from the 总览 panel, else tap each, then its train button (ProductingNode, paid with gold).
    VipArmyNode next to it is the paid 新兵增援权益 offer and is never pressed."""
    made = 0
    for kind in FACTORY.values():
        merge_kind(b, kind)             # an idle factory merges before it trains: once training it cannot
        fs = buildings(b, kind)
        top = max((i["level"] for i in fs), default=0)
        cap = merge_cap(b, kind)
        if cap and top < cap and len(fs) >= 2 and not all(i["idle"] for i in fs):    # all idle: the merge above failed
            # a training factory cannot merge, and the batches end one by one: training each as it comes free
            # keeps a pair from ever being idle together. Let them all run out, merge, then train again
            log(f"tools: train {kind}: held, lv{top} can merge up to lv{cap}")
            continue
        idle = [i for i in fs if i["idle"] and i["level"] == top]
        if not idle:
            continue
        count = Counter(i["level"] for i in fs)
        # 批量训练 fills every idle queue, lower ones too: an idle pair under the best level would then train
        # instead of merging, so with one around each best-level factory is trained by hand
        pair_waiting = any(i["idle"] and i["level"] < top and count[i["level"]] >= 2 for i in fs)
        if not pair_waiting and quick_train(b, kind, top):
            made += len(idle)
            continue
        for f in idle:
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
    """Drag from a to c: a short hold picks the unit (or the map) up, then a few moves."""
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
    return next(((sx, sy) for mx, my in ((70, 55), (50, 40)) for sx in range(150, 1480, 25)
                 for sy in range(120, 780, 20)
                 if bot.on_map(sx, sy) and all(abs(sx - j["x"]) > mx or abs(sy - j["y"]) > my for j in everything)),
                None)


def clear_point(b, i):
    """A point on unit i at least 32 px from every map button; None if the unit is covered. Troops are small, so
    their points stay close to the centre."""
    buttons = scene.buttons(b, "map")
    r = 8 if str(i["group"]).startswith("army") else 18
    # a troop's tile reaches about 20 px above and below its spot: 2r up still picks it
    for dx, dy in ((0, 0), (0, -r), (-r, -r // 2), (r, -r // 2), (0, r), (-r, r // 2), (r, r // 2), (0, -2 * r), (0, 2 * r)):
        x, y = int(i["x"] + dx), int(i["y"] + dy)
        if all(abs(x - j["x"]) > 32 or abs(y - j["y"]) > 32 for j in buttons):
            return x, y
    return None


def walk_closer(b, kind, a, t, hops, near):
    """Drag a towards t in hops, each onto open ground (or sea) up to ~450 px along the way, until a is within
    near tiles of t. Both re-read, or (None, None)."""
    for _ in range(hops):
        a, t = refind(b, kind, a, t)
        if not (a and t):
            return None, None
        if tile_dist(a, tile(t)) <= near:
            return a, t
        if not pan_pair_into_view(b, kind, a, a)[0]:     # centre a
            return None, None
        a, t = refind(b, kind, a, t)
        dx, dy = t["x"] - a["x"], t["y"] - a["y"]
        dist = (dx * dx + dy * dy) ** 0.5 or 1
        step = min(450, dist - 40)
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
    """Drag a onto t (same kind and level). "ok" when the game made one building a level higher; otherwise "gone" (either is no longer there at
    that level), "far",
    ("covered", ids), "away", "capped" (the game named a level cap) or "failed"."""
    b.close_popups()
    lv = t["level"]
    # 快速合成 merges a dragged pair's same-level neighbours too: a planned pair may already be gone
    if any((find(b, kind, j["id"]) or {}).get("level") != lv for j in (a, t)):
        return "gone"
    # a pair that does not fit on one screen is left for the player: dragging across screens does not work
    a, t = pan_pair_into_view(b, kind, a, t)
    if not (a and t):
        log(f"tools: {kind} lv{lv} pair farther apart than one screen, left for you")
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


CAPS = os.path.join(D, "merge_caps.json")      # {kind: lowest level the game refused to merge}; "4合1:<kind>": built_level


def load_caps():
    try:
        return json.load(open(CAPS))
    except (OSError, ValueError):
        return {}


def tile(i):
    return i["pos"] // 1000, i["pos"] % 1000


def centre(items):
    """Median tile of a kind: where its units gather."""
    xs, ys = sorted(tile(i)[0] for i in items), sorted(tile(i)[1] for i in items)
    return (xs[len(xs) // 2], ys[len(ys) // 2]) if items else (0, 0)


def tile_dist(i, c):
    x, y = tile(i)
    return ((x - c[0]) ** 2 + (y - c[1]) ** 2) ** 0.5


def plan_pairs(same, failed, c=None):
    """Disjoint pairs of one level, closest first, so both of a pair fit on one screen (ships spread over the sea).
    The one farther from the kind's centre c is dragged onto the nearer one, so merging pulls a kind together;
    pairs that failed once are left out."""
    cand = sorted(((x, y) for x in same for y in same
                   if (x["y"], x["x"]) > (y["y"], y["x"])
                   and (x["id"], y["id"]) not in failed and (y["id"], x["id"]) not in failed),
                  key=lambda p: (p[0]["x"] - p[1]["x"]) ** 2 + (p[0]["y"] - p[1]["y"]) ** 2)
    used, out = set(), []
    for x, y in cand:
        if x["id"] not in used and y["id"] not in used:
            used |= {x["id"], y["id"]}
            if c is not None and tile_dist(x, c) < tile_dist(y, c):
                x, y = y, x
            out.append((x, y))
    return out


def free(kind, i):
    """Can take part in a merge: troops not freshly trained (faded), factories not training (the game refuses to
    merge a 兵工厂, 造船厂 or 飞机厂 with troops in its queue)."""
    if kind in TRAINS:
        return i["idle"]
    return i.get("ready", True)


CAP_PROBE_EVERY = 3600     # the cap level is tried again this often: it rises only when someone researches the tech
_cap_probed = {}


def merge_kind(b, kind, only=None, limit=60):
    """Merge equal levels of a kind in pairs, highest level first, the one nearer the kind's centre as target, until
    no pair is left or the game refuses a level (tech cap). only: restrict to these building ids (the freshly built
    ones)."""
    caps = load_caps()
    # levels from the remembered cap up are skipped; the cap level itself is tried once an hour, since a tech
    # upgrade raises it (and the refusal opens the tech window)
    cap = caps.get(kind)
    probed = time.time() - _cap_probed.get(kind, 0) < CAP_PROBE_EVERY
    if cap is not None and any(i["level"] > cap for i in buildings(b, kind)):
        cap = None                      # a unit above the cap exists: tech went up since it was recorded
    capped, merged, failed, fails, covered = set(), 0, set(), {}, set()
    tech = merge_cap(b, kind)       # factories below their 合成 tech merge up first and are built back afterwards

    def allowed(lv):
        return lv not in capped and (cap is None or lv < cap or (lv == cap and not probed))

    for _ in range(60):
        if merged >= limit:
            break
        everything = buildings(b, kind)
        items = [i for i in everything if only is None or i["id"] in only]
        mid = centre(everything)
        count = Counter(i["level"] for i in everything)
        top = max(count, default=0)
        plan = []
        for lv in sorted(filter(allowed, {i["level"] for i in items}), reverse=True):   # highest level first
            # at their 合成 tech cap, factories merge their best level only when their minimum or more come out on
            # the next one; below it they merge up, and expand builds the count back
            if kind in TRAINS and lv == top and count[lv] < 2 * setting(b, kind) and not (tech and lv < tech):
                continue
            # units under a building's buttons cannot be dragged: leave them out
            plan = plan_pairs([i for i in items if i["level"] == lv and i["id"] not in covered
                               and free(kind, i)], failed, mid)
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
                _cap_probed[kind] = time.time()
            if res == "gone":               # taken by 快速合成 with an earlier pair: plan again from what is left
                break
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
                _cap_probed[kind] = time.time()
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
    now = [i for i in buildings(b, kind) if only is None or i["id"] in only]
    busy = sum(1 for i in now if not free(kind, i))
    log(f"tools: merge {kind}: {merged} merges, cap {cap}, now {sorted(i['level'] for i in now)}"
        + (f", {busy} busy training, left out" if busy and kind in TRAINS else ""))
    return merged


CONFIRM_JS = """(() => {
  // the game's own delete confirm (删除此部队, 删除此建筑): the panel's text, when it shows with its 确定
  const p = cc.find('UICanvas/TipsLayer/ConfirmPanel');
  if (!p || !p.activeInHierarchy) return null;
  const y = p.getComponentsInChildren(cc.Button).find(b => b.node.name === 'button_yes' && b.node.activeInHierarchy);
  return y ? p.getComponentsInChildren(cc.Label).map(l => l.string).join(' ') : null;
})()"""


def delete_confirm(b, what):
    """The 确定 of the game's delete confirm when its text says what (删除此部队, 删除此建筑) and names nothing paid;
    None otherwise."""
    text = b.p.call("Runtime.evaluate", expression=CONFIRM_JS, returnByValue=True)["result"].get("value") or ""
    if what not in text or scene.PAID_TEXT.search(text):
        return None
    return next((i for i in scene.buttons(b, "win") if i["name"] == "button_yes" and i["text"] == "确定"), None)


def hold(b, x, y, seconds):
    """Long-press at (x, y), then wait for what the press brings up (a unit's ring, a building's red bin)."""
    b.check()
    b.p.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
    b.p.call("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1)
    time.sleep(seconds)
    b.p.call("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)
    time.sleep(0.5)


def delete_unit(b, kind, u):
    """Long-press a unit until its ring shows, press the ring's delete, confirm the game's 删除部队. True when gone."""
    u, _ = pan_pair_into_view(b, kind, u, u)
    if not u:
        return False
    # a building's round buttons (train, the paid VipArmyNode offer) can sit over a unit: a press there opens them
    p = clear_point(b, u)
    if not p:
        log(f"tools: {kind} lv{u['level']} covered by a building's button, not deleting it")
        return False
    x, y = p
    hold(b, x, y, 1.8)                   # the hold ring fills, then the delete / merge / parade buttons show
    dele = [i for i in scene.buttons(b, "map") if i["path"].endswith("ArmyControlNode/delete")
            and abs(i["x"] - x) < 120 and abs(i["y"] - y) < 120]
    # the ring belongs to the unit that was picked up: it has to be this one and no other (a neighbour could be a
    # high-level unit, and a delete cannot be undone)
    ringed = b.p.call("Runtime.evaluate", returnByValue=True, expression=(
        "cc.find('Canvas/HomeMap/BuildingNode').getComponentsInChildren('ArmyItem').filter(a => {"
        " const r = cc.find('ContentNode/ArmyControlNode', a.node); return r && r.activeInHierarchy })"
        ".map(a => String(a._Id))"))["result"].get("value") or []
    if ringed != [u["id"]]:
        if dele:
            log(f"tools: {kind} lv{u['level']}: the delete ring is on {ringed}, not on {u['id']}; not deleting")
        dele = []
    if not dele:
        b.close_popups()
        return False
    b.click(dele[0]["x"], dele[0]["y"], wait=0.6)
    yes = delete_confirm(b, "删除此部队")
    if not yes:
        b.close_popups()
        return False
    b.click(yes["x"], yes["y"], wait=0.6)
    return find(b, kind, u["id"]) is None


BUILDING_DELETE_JS = """(() => {
  // the 删除 (red bin) a held building shows, with BuildingDeleteBg drawn over the building it belongs to
  const L = [];
  const walk = n => { if (n.name === 'BtnDelete' || n.name === 'BuildingDeleteBg') L.push(n); n.children.forEach(walk) };
  walk(cc.find('Canvas/HomeMap/BuildingUINode'));
  const cam = cc.Camera.main, cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
  const r = cc.game.canvas.getBoundingClientRect(), k = cam.zoomRatio * r.height / cc.view.getDesignResolutionSize().height;
  const at = n => { const w = n.convertToWorldSpaceAR(cc.v2(0, 0)); return [r.left + r.width / 2 + (w.x - cw.x) * k, r.top + r.height / 2 - (w.y - cw.y) * k] };
  const btn = L.find(n => n.name === 'BtnDelete' && n.activeInHierarchy), bg = L.find(n => n.name === 'BuildingDeleteBg' && n.activeInHierarchy);
  return btn && bg ? {btn: at(btn), on: at(bg)} : null;
})()"""


def delete_building(b, kind, u):
    """Hold a building until its red bin shows, press it, confirm the game's 删除建筑 (free). True when gone."""
    u, _ = pan_pair_into_view(b, kind, u, u)
    if not u or not free(kind, u):
        return False
    # a little below the spot is the building's body; the coin bubble and round buttons above take the press
    buttons = scene.buttons(b, "map")
    p = next(((int(u["x"] + dx), int(u["y"] + dy)) for dx, dy in ((0, 12), (0, 20), (-12, 12), (12, 12), (0, 0))
              if all(abs(u["x"] + dx - j["x"]) > 32 or abs(u["y"] + dy - j["y"]) > 32 for j in buttons)), None)
    if not p:
        log(f"tools: {kind} lv{u['level']} covered by buttons, not deleting it")
        return False
    hold(b, *p, 2.0)
    v = b.p.call("Runtime.evaluate", expression=BUILDING_DELETE_JS, returnByValue=True)["result"].get("value")
    # the bin belongs to the building that was picked up: it has to be this one (a delete cannot be undone)
    if not v or abs(v["on"][0] - u["x"]) > 40 or abs(v["on"][1] - u["y"]) > 60:
        log(f"tools: {kind} lv{u['level']}: no delete button over it ({v}), not deleting")
        b.close_popups()
        return False
    b.click(int(v["btn"][0]), int(v["btn"][1]), wait=1.0)
    yes = delete_confirm(b, "删除此建筑")
    if not yes:
        b.close_popups()
        return False
    b.click(yes["x"], yes["y"], wait=1.0)
    return find(b, kind, u["id"]) is None


def prune_singles(b, kind):
    """Delete a 金矿 alone on a level under the one a 4-into-1 batch comes out at: nothing can ever pair with it
    (a batch that failed half way leaves such). Only while the kind keeps its minimum (设置) without it."""
    items = buildings(b, kind)
    count = Counter(i["level"] for i in items)
    lone = [i for i in items if count[i["level"]] == 1 and i["level"] < built_level(kind) and free(kind, i)]
    gone = 0
    for i in sorted(lone, key=lambda i: i["level"]):
        if len(items) - gone - 1 < setting(b, kind):
            break
        gone += delete_building(b, kind, i)
    if lone:
        log(f"tools: prune {kind}: deleted {gone} of {[i['level'] for i in lone]}, a batch comes out at lv{built_level(kind)}")
    return gone


def top_after_merges(levels):
    """How many stand on the best level once every lower pair has merged up, training ones included: those merge
    when their queue is done, so they count as on their way."""
    count = Counter(levels)
    top, carry = max(count, default=0), 0
    for lv in range(min(count, default=0), top):
        carry = (count[lv] + carry) // 2
    return count[top] + carry


def prune_factories(b, kind):
    """Delete the idle factories under the kind's best level once its minimum (设置) stand on it, and only those
    with no partner on their level (training ones count): a lone one trains troops that never pair with the best
    ones. A pair stays and merges up, past the minimum if so."""
    fs = buildings(b, kind)
    count = Counter(i["level"] for i in fs)
    top = max(count, default=0)
    if count[top] < setting(b, kind):
        return 0
    low = sorted((i for i in fs if i["level"] < top and count[i["level"]] == 1 and free(kind, i)),
                 key=lambda i: i["level"])
    gone = sum(1 for i in low if delete_building(b, kind, i))
    if low:
        log(f"tools: prune {kind}: deleted {gone} of {[i['level'] for i in low]}, best lv{top}")
    return gone


FACTORY = {"战车": "兵工厂", "船": "造船厂", "飞机": "飞机厂"}
STORE = {"战车": scene.STORES["车库"], "船": scene.STORES["船坞"], "飞机": scene.STORES["机场"]}     # where each troop kind is stored and merged
TRAINS = set(FACTORY.values())          # buildings that train troops


def lone_levels(levels, floor, gap=3):
    """The levels whose unit will never find a partner: alone on its level, below floor (what the factories train;
    new units come at the factory's level), and gap or more levels under the best. Shared by prune on the ground
    and scene.store_prune in the 车库/船坞/机场."""
    count, top = Counter(levels), max(levels)
    return {lv for lv, n in count.items() if n == 1 and lv < floor and lv <= top - gap}


def prune(b, kind):
    """Delete units on the ground that will never find a partner (lone_levels)."""
    units = buildings(b, kind)
    made = [i["level"] for i in buildings(b, FACTORY[kind])]
    if not units or not made:
        return 0
    lone = lone_levels([i["level"] for i in units], min(made))
    doomed = [i for i in units if i["level"] in lone]
    gone = sum(1 for i in sorted(doomed, key=lambda i: i["level"]) if delete_unit(b, kind, i))
    log(f"tools: prune {kind}: deleted {gone} of {[i['level'] for i in doomed]}")
    return gone


def gather(b, kind, radius=6, limit=20):
    """Drag units more than radius tiles from the kind's centre in towards it, highest level first. Only units on
    the same screen as the group: farther ones are left for the player."""
    moved, stuck = 0, set()
    for _ in range(limit):
        units = [i for i in buildings(b, kind) if free(kind, i)]
        c = centre(units)
        out = sorted((i for i in units if tile_dist(i, c) > radius and i["id"] not in stuck), key=lambda i: -i["level"])
        if not out:
            break
        a = out[0]
        t = min((i for i in units if tile_dist(i, c) <= radius), key=lambda i: tile_dist(i, tile(a)), default=None)
        if not t:
            break
        before = tile(a)
        if not all(pan_pair_into_view(b, kind, a, t)):
            log(f"tools: gather {kind}: lv{a['level']} at {before} is a screen away, left for you")
            stuck.add(a["id"])
            continue
        walk_closer(b, kind, a, t, hops=1, near=radius // 2)
        a2 = find(b, kind, a["id"])
        if not a2 or tile(a2) == before:
            log(f"tools: gather {kind}: lv{a['level']} at {before} would not move")
            stuck.add(a["id"])
            continue
        moved += 1
    log(f"tools: gather {kind}: moved {moved}")
    return moved


def clean(b, kind):
    """Merge a troop kind, delete what can never merge (merging again when any went), then pull the rest together."""
    merge_kind(b, kind)
    if prune(b, kind):
        merge_kind(b, kind)
    gather(b, kind)


def built_level(kind, lv=None):
    """Level a 4-into-1 batch of kind ends at, kept in merge_caps.json as "4合1:<kind>"; learnt at the first try
    and refreshed by every batch (it rises with tech)."""
    caps = load_caps()
    if lv is None:
        return caps.get("4合1:" + kind, 0)
    caps["4合1:" + kind] = lv
    json.dump(caps, open(CAPS, "w"), ensure_ascii=False)


def fill_single(b, kind, rounds=3):
    """A building alone on a level under the kind's best: build 4-into-1 batches until one of them reaches its
    level, then merge the two. Skipped when a batch already comes out above it."""
    for _ in range(rounds):
        items = buildings(b, kind)
        count = Counter(i["level"] for i in items)
        top = max(count) if count else 0
        singles = [next(i for i in items if i["level"] == lv)
                   for lv in sorted(lv for lv, n in count.items() if n == 1 and lv < top)]
        lone = None
        for i in singles:               # one that cannot be filled is skipped, the higher ones are still tried
            if built_level(kind) > i["level"]:
                log(f"tools: {kind} lv{i['level']} alone: a 4-into-1 batch comes out at lv{built_level(kind)}, cannot pair it")
            elif not free(kind, i):
                log(f"tools: {kind} lv{i['level']} alone but training, not filling it now")
            else:
                lone = i
                break
        if not lone:
            return
        lv, lone = lone["level"], lone["id"]
        mine = set()
        for _ in range(4):
            new = build_batch(b, kind, 4)
            if not new:
                return
            merge_kind(b, kind, only=new)
            if len(new) == 1:
                built_level(kind, next(i["level"] for i in buildings(b, kind) if i["id"] in new))
            mine |= new
            merge_kind(b, kind, only=mine)
            got = [i for i in buildings(b, kind) if i["id"] in mine]
            if any(i["level"] == lv for i in got) or min((i["level"] for i in got), default=lv + 1) > lv:
                break
        hit = next((i["id"] for i in buildings(b, kind) if i["id"] in mine and i["level"] == lv), None)
        if not hit:
            return log(f"tools: {kind} lv{lv} alone: new ones came out at {sorted(i['level'] for i in got)}")
        merge_kind(b, kind, only={hit, lone})


def merge_troops(b, kinds):
    """Each kind has one store (车库, 船坞, 机场; only one of each can be built, 50 places): 一键合成 merges inside
    first, then the troops left on the ground are merged on the map pair by pair, the old way."""
    scene.store_merge(b, groups=[STORE[k] for k in kinds])
    for k in kinds:
        log(f"tools: {k} store {scene.store_room.get(STORE[k], [])}, merging on the ground")
        clean(b, k)


def merge_building(b, kind):
    merge_kind(b, kind)
    fill_single(b, kind)
    if make_even(b, kind):
        fill_single(b, kind)            # the new one is raised to the kind's best level


def make_even(b, kind):
    """An odd count gets one more: a 4-into-1 batch. True when it added exactly one. Factories are not added to: they
    are only added to while fewer than their minimum (设置) stand on their best level (upgrade_kind)."""
    if kind in TRAINS or len(buildings(b, kind)) % 2 == 0:
        return False
    new = build_batch(b, kind, 4)
    if not new:
        return False
    merge_kind(b, kind, only=new)
    log(f"tools: {kind} count was odd, added {len(new)}")
    return len(new) == 1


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
  // the card strip scrolls sideways: only cards inside its mask can be tapped
  const sv = panel.getComponentsInChildren(cc.ScrollView).find(v => v.node.activeInHierarchy && v.horizontal);
  let view = null;
  if (sv) {
    const m = sv.content.parent, c = spot(m), k = cc.Camera.findCamera(m).zoomRatio * r.height / d.height;
    view = [Math.round(c[0] - m.width * m.anchorX * k), Math.round(c[0] + m.width * (1 - m.anchorX) * k)];
  }
  return JSON.stringify({cards, view, build: lab ? spot(lab.node.parent) : null});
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
    for _ in range(4):                  # scroll the strip until the card is inside its mask
        if not card or not panel["view"] or panel["view"][0] + 50 < card[0] < panel["view"][1] - 50:
            break
        mid = sum(panel["view"]) / 2
        shift = max(-300, min(300, mid - card[0]))
        drag(b, (mid - shift / 2, card[1]), (mid + shift / 2, card[1]))
        time.sleep(0.6)
        panel = build_panel(b)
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



# ---- 扩建: merge up, keep each kind at its 设置 minimum, more 金矿 as far as the free ground allows ----

EXPAND_MAX = next(r[4] for r in bot.CFG_ROWS if r[0] == "金矿")   # our own ceiling, not the game's: every building is more to merge
TROOP_ROOM = {"兵工厂": 4, "飞机厂": 4}     # ground tiles its 4-troop batch needs


def free_slots(isl, pt, keep_off=()):
    """How many 2x2 buildings still fit on the free ground (pt 1) or sea (pt 0): the best coset, packed greedily."""
    u = {"id": "", "group": 0, "w": 2, "h": 2, "pt": pt}
    best = 0
    for c in {coset(p) for p in isl.terrain(u)}:
        taken, n = set(keep_off), 0
        for p in sorted(isl.terrain(u)):
            if coset(p) == c and isl.fits(u, p, keep_off=taken):
                taken |= set(foot(p, 2, 2))
                n += 1
        best = max(best, n)
    return best


def plan_growth(isl, counts):
    """[(kind, why)]: another 金矿 while the free ground keeps room for every factory's troops. Factories do not
    grow: troops are capped by the merge tech, more factories only make more of the same level."""
    ground = sum(1 for t in isl.ground if t not in isl.own) \
        - sum(TROOP_ROOM.get(k, 0) * counts.get(k, 0) for k in TROOP_ROOM)
    if counts.get("金矿", 0) < EXPAND_MAX and ground >= 4 and free_slots(isl, 1) >= 1:
        return [("金矿", f"room left {ground}")]
    return []


UPGRADE = ("金矿", *FACTORY.values())


def setting(b, key):
    """The page's 设置 value for a key of bot.CFG_ROWS. A value out of range falls back to the default."""
    _, _, default, low, top = next(r for r in bot.CFG_ROWS if r[0] == key)
    v = getattr(b, "cfg", {}).get(key)
    return v if isinstance(v, int) and low <= v <= top else default


EXPAND_BUDGET = 1500        # seconds after which expand starts no new part; its closing train_all still runs


def expand(b, budget=EXPAND_BUDGET):
    """The hourly building round:
    1. troops merge first, in the 车库/船坞/机场
    2. 金矿 up to its best level and at least its minimum, factories up to their minimum on their best level and the
       lower ones deleted: upgrade_kind
    3. an 8-into-1 金矿 while the ground has room: plan_growth
    4. tidy the island, then train every kind (unless 自动造兵 is off)
    Gold only."""
    end = time.time() + budget
    scene.store_merge(b)
    for kind in UPGRADE:
        if time.time() < end:
            upgrade_kind(b, kind, end)
    counts = {k: len(buildings(b, k)) for k in UPGRADE}
    plans = plan_growth(Island(b), counts)
    log(f"tools: expand counts {counts}, plan {plans}")
    for kind, why in plans:            # next hour's merge pairs it up
        if time.time() > end:
            break
        build_kind(b, kind)
        log(f"tools: expand 8合1 {kind} ({why}): now {len(buildings(b, kind))}")
    if time.time() < end:
        arrange(b)                      # new buildings land wherever the game puts them
    b.train_all()                       # skipped while 自动造兵 is off in the page


def upgrade_kind(b, kind, end):
    """Merge a kind's pairs, raise the lone lower ones with 4-into-1 batches and add new ones, until 金矿 all stand
    on their best level at their minimum or more, and each factory kind has its minimum on its best level (设置);
    or nothing changes.
    Then the lone factories under the best level are deleted (prune_factories). Busy factories sit out (training
    ones cannot merge) but count toward the minimum by the level their pairs reach (top_after_merges): nothing is
    built for a level they will fill."""
    def done(levels):
        if kind in TRAINS:
            return top_after_merges(levels) >= setting(b, kind)
        return len(set(levels)) == 1 and len(levels) >= setting(b, kind)
    for _ in range(12):
        if time.time() > end:
            break
        before = sorted(i["level"] for i in buildings(b, kind))
        merge_kind(b, kind)
        fill_single(b, kind, rounds=6)
        now = sorted(i["level"] for i in buildings(b, kind))
        if (kind in TRAINS and not done(now)) or (kind not in TRAINS and len(now) < setting(b, kind)):
            grow(b, kind)
        after = sorted(i["level"] for i in buildings(b, kind))
        if after == before or done(after):
            break
    if kind in TRAINS:
        prune_factories(b, kind)
    else:
        prune_singles(b, kind)
    log(f"tools: upgrade {kind}: {sorted(Counter(i['level'] for i in buildings(b, kind)).items())}")


def merge_down(b):
    """Merge every pair of each building kind up to its tech cap; expand builds 金矿 and the factories back to their
    minimum."""
    for kind in UPGRADE:
        merge_kind(b, kind)


def merge_all(b):
    """一键合并: every building kind's pairs up to the tech cap (expand builds 金矿 and the factories back to their
    minimum), every troop kind in its store."""
    merge_down(b)
    merge_troops(b, tuple(FACTORY))

def grow(b, kind):
    """One more of a kind: a 4-into-1 batch, raised to the kind's best level. False when nothing was built."""
    new = build_batch(b, kind, 4)
    if not new:
        return False
    merge_kind(b, kind, only=new)
    fill_single(b, kind)
    return True

# ---- 一键整理: 金矿 at the top of the island, 兵工厂 at the bottom, 造船厂 in a row ----

ISLAND_JS = """(() => {
  // the home island as tiles: ground and sea, the owner of each occupied tile, and every unit by its tile
  const U = __require('HomeMapUtils').default, DC = __require('DataCenter'), UD = (DC.DATA || DC.default.DATA).UserData;
  const T = __require('TableManager').TABLE, TN = __require('TableName').TableName;
  const ground = [], sea = [], own = {}, units = {}, noBuild = {};
  for (const k in UD.HomeFreePoints) {
    if (UD.HomeFreePoints[k] != 1 || UD.HomeObstaclePoints[k] == 1) continue;
    if (U.checkPointTypeLegal(+k, 1)) ground.push(+k); else if (U.checkPointTypeLegal(+k, 0)) sea.push(+k);
  }
  for (const k in UD.HomeItemPoints) { const v = UD.HomeItemPoints[k]; if (v && v.itemType != -1) own[k] = v.ownerPos; }
  for (const n of cc.find('Canvas/HomeMap/BuildingNode').children) {
    if (!n.active) continue;
    const c = n.getComponent('BuildingItem'), a = n.getComponent('ArmyItem');
    if (c && c._cfgData) {
      const d = c._cfgData;
      units[c._Pos] = {id: String(c._UserBuildingId), group: d.group, level: c._Level, w: d.width, h: d.height || d.width,
                       pt: d.point_type};
      if (!(d.group in noBuild)) noBuild[d.group] = ground.filter(p => !U.checkBuildingLegalInPoint(d.id, p));
    } else if (a) {
      const d = T.getTableDataById(TN.ARMY, String(a._ArmyId || a._Id)) || {};
      units[a._Pos] = {id: String(a._Id), group: 'army' + a._GroupId, level: a._Level, w: d.width || 1, h: d.height || 1,
                       pt: d.point_type};
    }
  }
  return JSON.stringify({ground, sea, own, units, noBuild});
})()"""

TILE_JS = """(ps => {
  // the screen spot of each tile, the same spot game.js gives a unit standing on it
  const U = __require('HomeMapUtils').default, home = cc.find('Canvas/HomeMap/BuildingNode');
  const cam = cc.Camera.main, cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), k = cam.zoomRatio * r.height / d.height;
  return JSON.stringify(ps.map(p => { const w = home.convertToWorldSpaceAR(U.getNodePos(U.getMapPosByPosId(p)));
    return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)]; }));
})"""

ARRANGE = (("金矿", "top"), ("兵工厂", "bottom"), ("飞机厂", "bottom"), ("造船厂", "row"))    # 飞机厂 stack on the 兵工厂


def evaluate(b, expression):
    return json.loads(b.p.call("Runtime.evaluate", expression=expression, returnByValue=True)["result"]["value"])


class Island:
    """One read of the island. Tiles are pos ids x*1000+y; a unit stands on its pos and covers foot(pos, w, h)."""

    def __init__(self, b):
        m = evaluate(b, ISLAND_JS)
        self.ground, self.sea = set(m["ground"]), set(m["sea"])
        self.own = {int(k): v for k, v in m["own"].items()}
        self.units = {int(k): u for k, u in m["units"].items()}
        self.by_id = {u["id"]: p for p, u in self.units.items()}
        self.no_build = {int(g): set(v) for g, v in m["noBuild"].items()}

    def terrain(self, u):
        return self.ground if u["pt"] == 1 else self.sea

    def fits(self, u, pos, movable=(), keep_off=()):
        """u could stand on pos once the units on movable tiles move away; keep_off tiles stay empty."""
        tiles = foot(pos, u["w"], u["h"])
        land, banned = self.terrain(u), self.no_build.get(u["group"], ())
        me = self.by_id.get(u["id"])
        return all(t in land and t not in banned and t not in keep_off
                   and (self.own.get(t) in (None, me) or self.own.get(t) in movable) for t in tiles)


def foot(pos, w, h):
    x, y = divmod(pos, 1000)
    return [(x - r + s) * 1000 + y + r + s for r in range(h) for s in range(w)]


def coset(pos):
    """Same-size buildings packed edge to edge sit on a lattice of steps (2, 2) and (2, -2); four of them cover the
    island. Slots from one coset line up like bricks."""
    x, y = divmod(pos, 1000)
    return (x + y) // 2 % 2, (x - y) // 2 % 2


def pick_slots(isl, u, n, key, movable, keep_off):
    """n slots for units shaped like u, the n best by key on whichever coset lets them sit closest to the edge;
    a coset that already holds more of them wins a tie."""
    land = isl.terrain(u)
    cands = [p for p in land if isl.fits(u, p, movable, keep_off)]
    best = None
    for c in {coset(p) for p in cands}:
        chosen, used = [], set()
        for p in sorted((p for p in cands if coset(p) == c), key=key):
            tiles = foot(p, u["w"], u["h"])
            if used.isdisjoint(tiles):
                chosen.append(p)
                used |= set(tiles)
                if len(chosen) == n:
                    break
        if len(chosen) < n:
            continue
        score = (sum(key(p)[0] for p in chosen), -sum(isl.units.get(p, {}).get("group") == u["group"] for p in chosen))
        if not best or score < best[0]:
            best = (score, chosen)
    return best[1] if best else None


def row_slots(isl, u, n, movable, keep_off, near):
    """n slots in one straight line (screen row or either diagonal), the line closest to near."""
    cands = {p for p in isl.terrain(u) if isl.fits(u, p, movable, keep_off)}
    nx, ny = near
    best = None
    for p in cands:
        x, y = divmod(p, 1000)
        for dx, dy in ((4, 0), (2, 2), (2, -2)):
            line = [(x + dx * i) * 1000 + y + dy * i for i in range(n)]
            if all(q in cands for q in line):
                cost = sum((q // 1000 - nx) ** 2 + (q % 1000 - ny) ** 2 for q in line) + (0 if dy == 0 else 40)
                if not best or cost < best[0]:
                    best = (cost, line)
    return best[1] if best else None


def plan_arrange(isl):
    """{kind: [slot pos]}: 金矿 fill the island from the top row down, 兵工厂 from the bottom up, 造船厂 a line
    near where they are. Rows fill from the middle of the island outwards."""
    movable = {p for p, u in isl.units.items()
               if str(u["group"]).startswith("army") or u["group"] in [KINDS[k] for k, _ in ARRANGE]}
    ys = sorted(p % 1000 for p in isl.ground)

    def tip(rows):      # middle x of the island's first rows from one end
        xs = [p // 1000 for p in isl.ground if p % 1000 in rows]
        return sum(xs) / len(xs) if xs else 0
    ends = {"top": tip(set(ys[:40])), "bottom": tip(set(ys[-40:]))}
    plan, keep_off = {}, set()
    for kind, where in ARRANGE:
        mine = [(p, u) for p, u in isl.units.items() if u["group"] == KINDS[kind]]
        if not mine:
            continue
        u = mine[0][1]
        if where == "row":
            near = (sum(p // 1000 for p, _ in mine) / len(mine), sum(p % 1000 for p, _ in mine) / len(mine))
            slots = row_slots(isl, u, len(mine), movable, keep_off, near)
        else:
            # rows from that end, kept close to the tip so the block stays compact
            sign, cx = (1 if where == "top" else -1), ends[where]
            slots = pick_slots(isl, u, len(mine), lambda p: (sign * (p % 1000) + abs(p // 1000 - cx) / 2,
                                                             abs(p // 1000 - cx)), movable, keep_off)
        if not slots:
            log(f"tools: arrange {kind}: no room for {len(mine)} in one block")
            continue
        plan[kind] = slots
        for s in slots:
            keep_off |= set(foot(s, u["w"], u["h"]))
    return plan


def dist2(p, q):
    return (p // 1000 - q // 1000) ** 2 + (p % 1000 - q % 1000) ** 2


def match(units, slots):
    """{unit id: slot} for [(pos, unit)]: one already on a slot keeps it; the rest pair up shortest distance first,
    which keeps the total walk short."""
    out, open_ = {}, set(slots)
    for p, u in units:
        if p in open_:
            out[u["id"]] = p
            open_.discard(p)
    pairs = sorted((dist2(p, s), u["id"], s) for p, u in units if u["id"] not in out for s in open_)
    for _, uid, s in pairs:
        if uid not in out and s in open_:
            out[uid] = s
            open_.discard(s)
    return out


def assign(isl, kind, slots):
    """Highest level on the first slots (the block's outer end), each level next to its own; within a level the
    nearest ones take the slots, so few move."""
    mine = sorted(((p, u) for p, u in isl.units.items() if u["group"] == KINDS[kind]), key=lambda pu: -pu[1]["level"])
    out, at = {}, 0
    for lv in sorted({u["level"] for _, u in mine}, reverse=True):
        band = [(p, u) for p, u in mine if u["level"] == lv]
        out.update(match(band, slots[at:at + len(band)]))
        at += len(band)
    return out


def move_unit(b, uid, pos):
    """Drag unit uid so it stands on tile pos. Both ends are panned into view first. True when it landed there."""
    for _ in range(3):
        i = next((j for j in all_buildings(b) if j["id"] == uid), None)
        if not i:
            return False
        if i["pos"] == pos:
            return True
        dst = evaluate(b, f"({TILE_JS})([{pos}])")[0]
        grab = clear_point(b, i)
        if grab and bot.on_map(*grab) and bot.on_map(*dst) and 60 < dst[0] < 1450 and 100 < dst[1] < 780:
            drag(b, grab, (dst[0] + grab[0] - int(i["x"]), dst[1] + grab[1] - int(i["y"])))
            time.sleep(0.6)
            now = next((j for j in all_buildings(b) if j["id"] == uid), None)
            return bool(now and now["pos"] == pos)
        mx, my = (i["x"] + dst[0]) / 2, (i["y"] + dst[1]) / 2
        if not scene.drag_map(b, max(-500, min(500, 800 - mx)), max(-280, min(280, 430 - my))):
            return False
        time.sleep(0.4)
    return False


HOP = (36, 24)      # tiles (x, y) one drag can cover with both ends on screen: about 28 px and 20 px a tile


class Sim:
    """The island's occupancy, changed move by move while a plan is worked out."""

    def __init__(self, isl):
        self.isl = isl
        self.unit = {u["id"]: u for u in isl.units.values()}
        self.at = {u["id"]: p for p, u in isl.units.items()}
        self.tile = {}          # tile -> unit id, or "" for something that never moves
        for t, owner in isl.own.items():
            self.tile[t] = isl.units[owner]["id"] if owner in isl.units else ""

    def free(self, uid, pos, keep_off=()):
        u = self.unit[uid]
        land, banned = self.isl.terrain(u), self.isl.no_build.get(u["group"], ())
        return all(t in land and t not in banned and t not in keep_off and self.tile.get(t) in (None, uid)
                   for t in foot(pos, u["w"], u["h"]))

    def blockers(self, uid, pos):
        u = self.unit[uid]
        return {self.tile[t] for t in foot(pos, u["w"], u["h"]) if self.tile.get(t) not in (None, uid)}

    def move(self, uid, pos):
        u = self.unit[uid]
        for t in foot(self.at[uid], u["w"], u["h"]):
            self.tile.pop(t, None)
        for t in foot(pos, u["w"], u["h"]):
            self.tile[t] = uid
        self.at[uid] = pos

    def route(self, uid, slot):
        """slot, or free stops on the way to it when it is more than a screen away; None when there is no way."""
        stops, here = [], self.at[uid]
        for _ in range(5):
            if abs(slot // 1000 - here // 1000) <= HOP[0] and abs(slot % 1000 - here % 1000) <= HOP[1]:
                return stops + [slot]
            near = [p for p in self.isl.terrain(self.unit[uid]) if self.free(uid, p)
                    and abs(p // 1000 - here // 1000) <= HOP[0] and abs(p % 1000 - here % 1000) <= HOP[1]]
            nxt = min(near, key=lambda p: dist2(p, slot), default=None)
            if nxt is None or dist2(nxt, slot) >= dist2(here, slot):
                return None
            stops.append(nxt)
            here = nxt
        return None


def plan_moves(isl, targets, keep_off, fixed=()):
    """Every drag, in order, that brings each unit to its slot: [(unit id, tile)]. A unit whose slot is free goes
    straight there, nearest to the last drag first so the map pans little. When none is free, a unit in the way
    steps aside onto a spare tile off every slot; one with a slot of its own comes back to it later. Units in fixed,
    and units with no way to their slot, are left where they are."""
    sim = Sim(isl)
    pending = {uid: s for uid, s in targets.items() if uid in sim.at and sim.at[uid] != s and uid not in fixed}
    moves, last = [], None

    def go(uid, path):
        nonlocal last
        for p in path:
            moves.append((uid, p))
            sim.move(uid, p)
        last = path[-1]

    for _ in range(4 * len(pending) + 10):
        if not pending:
            break
        near = lambda uid: dist2(last, sim.at[uid]) if last is not None else 0
        ready = sorted((uid for uid, s in pending.items() if sim.free(uid, s)), key=near)
        if ready:
            uid = ready[0]
            path = sim.route(uid, pending.pop(uid))
            if path:
                go(uid, path)
            continue
        uid = min(pending, key=near)
        stuck = True
        for o in sim.blockers(uid, pending[uid]):
            if o == "" or o in fixed:
                break
            ou = sim.unit[o]
            avoid = keep_off | set(foot(pending[uid], sim.unit[uid]["w"], sim.unit[uid]["h"]))
            spots = [p for p in isl.terrain(ou) if sim.free(o, p, avoid)]
            spot = min(spots, key=lambda p: dist2(p, sim.at[o]), default=None)
            path = spot is not None and sim.route(o, spot)
            if not path:
                break
            go(o, path)
            stuck = False
        if stuck:
            pending.pop(uid)
    return moves


def run_moves(b, targets, keep_off, what):
    """Plan, then drag. A drag that fails marks its unit as fixed and the rest is planned again from a fresh read."""
    fixed = set()
    for _ in range(4):
        moves = plan_moves(Island(b), targets, keep_off, fixed)
        if not moves:
            break
        log(f"tools: arrange {what}: {len(moves)} drags planned")
        for uid, pos in moves:
            b.check()
            if not move_unit(b, uid, pos):
                fixed.add(uid)
                break
        else:
            break
    isl = Island(b)
    done = sum(isl.by_id.get(u) == s for u, s in targets.items())
    log(f"tools: arrange {what}: {done}/{len(targets)} in place" + (f", {len(fixed)} would not move" if fixed else ""))


def arrange(b):
    isl = Island(b)
    plan = plan_arrange(isl)
    keep_off, targets = set(), {}
    for kind, slots in plan.items():
        u = next(u for u in isl.units.values() if u["group"] == KINDS[kind])
        keep_off |= {t for s in slots for t in foot(s, u["w"], u["h"])}
        targets.update(assign(isl, kind, slots))
    run_moves(b, targets, keep_off, "建筑")
    for kind in FACTORY:
        isl = Island(b)
        t = troop_plan(isl, kind, keep_off)
        if t:
            u = isl.units[isl.by_id[next(iter(t))]]
            run_moves(b, t, keep_off | {q for s in t.values() for q in foot(s, u["w"], u["h"])}, kind)


def troop_plan(isl, kind, keep_off):
    """{unit id: slot}: troops in rows, read like text from the top, highest level first, so each level sits
    together. 战车 start under the 金矿, 船 gather round the 造船厂. A unit already on a slot of its level stays."""
    have = [(p, u) for p, u in isl.units.items() if u["group"] == KINDS[kind]]
    if not have:
        return {}
    u = have[0][1]
    movable = {p for p, v in isl.units.items() if v["group"] == u["group"]}
    cands = [p for p in isl.terrain(u) if isl.fits(u, p, movable, keep_off)]
    if kind == "船":
        yards = [p for p, v in isl.units.items() if v["group"] == KINDS[FACTORY[kind]]] or [p for p, _ in have]
        cx, cy = sum(p // 1000 for p in yards) / len(yards), sum(p % 1000 for p in yards) / len(yards)
        order = lambda p: (p // 1000 - cx) ** 2 + (p % 1000 - cy) ** 2
    else:       # between the 金矿 block and the 兵工厂 block when there is room, under the 金矿 otherwise
        top = max((p % 1000 for p, v in isl.units.items() if v["group"] == KINDS["金矿"]), default=0) + 2
        low = min((p % 1000 for p, v in isl.units.items() if v["group"] in (KINDS["兵工厂"], KINDS["飞机厂"])),
                  default=999)
        if sum(top < p % 1000 < low for p in cands) >= len(have):
            cands = [p for p in cands if top < p % 1000 < low]
        order = lambda p: (p % 1000, p // 1000)
    slots, used = [], set()
    for p in sorted(cands, key=order):
        tiles = foot(p, u["w"], u["h"])
        if used.isdisjoint(tiles):
            slots.append(p)
            used |= set(tiles)
            if len(slots) == len(have):
                break
    slots.sort(key=lambda p: (p % 1000, p // 1000))
    return assign(isl, kind, slots)


JOBS = {f"merge:{k}": (lambda b, k=k: merge_building(b, k)) for k in BUILDABLE}
JOBS.update({f"merge:{k}": (lambda b, k=k: merge_troops(b, (k,))) for k in FACTORY})
JOBS["clean:all"] = lambda b: merge_troops(b, tuple(FACTORY))
JOBS["merge:all"] = merge_all
JOBS.update({f"build:{k}": (lambda b, k=k: build_kind(b, k)) for k in BUILDABLE})
JOBS["train:all"] = train_all
JOBS["arrange:island"] = arrange
JOBS["expand:island"] = expand
JOBS["latest:rts"] = lambda b: scene.rts_play(b, "latest")
JOBS["prev:rts"] = lambda b: scene.rts_play(b, "prev")
JOBS.update({f"build4:{k}": (lambda b, k=k: build_kind(b, k, rounds=1)) for k in BUILDABLE})    # 4 into 1
JOBS.update({f"merge2:{k}": (lambda b, k=k: merge_kind(b, k, limit=2)) for k in KINDS})        # two merges only


def run(b, job):
    fn = JOBS.get(job)
    if not fn:
        return log(f"tools: unknown job {job}")
    log(f"tools: start {job}")
    gems = b.diamonds()
    try:
        fn(b)
    finally:
        log(f"tools: end {job}")
        b.watch_diamonds(job, gems)


if __name__ == "__main__":
    import sys

    class Manual(bot.Bot):
        def __init__(self):             # no viewport override: it would be dropped for the bot when we exit
            self.p = bot.Page()
            self.job, self.job_stop = "", False
            self.deadline = None

        def check(self):
            pass

    m = Manual()
    if sys.argv[1] == "list":
        for k in KINDS:
            print(k, sorted(i["level"] for i in buildings(m, k)))
    else:
        run(m, sys.argv[1])
