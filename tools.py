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
    so it is pressed only while the row says 空闲. True when confirmed and gold did not run short."""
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
    short = gold_short(b)               # train_all then trains each by hand, where the 金币砰砰宝箱 is opened
    b.close_popups()
    if short:
        log(f"tools: quick train {kind}: short of gold")
    return not short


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


def gold_short(b):
    """The game says gold ran out: a 金币不足 toast or the 需要金币以继续 dialog."""
    msgs = scene.tips(b)
    return "金币不足" in msgs or "需要金币" in msgs


def open_coin_box(b):
    """Short of gold while building or training: a third of the 金币砰砰宝箱 opened, even with 开金币砰砰宝箱 off
    (the player). True when it opened."""
    b.close_popups()
    got = scene.COIN_BOX in scene.use_bag_items(b, coins=True)
    log(f"tools: short of gold, 金币砰砰宝箱 {'opened' if got else 'not opened'}")
    return got


def train_all(b):
    """Queue troops in the idle 兵工厂, 造船厂 and 飞机厂 of the kind's best level (a lower one trains units that never find a
    partner): 批量训练 from the 总览 panel, else tap each, then its train button (ProductingNode, paid with gold) 4 times.
    VipArmyNode next to it is the paid 新兵增援权益 offer and is never pressed."""
    made, coins_opened = 0, False
    for kind in FACTORY.values():
        merge_kind(b, kind)             # an idle factory merges before it trains: once training it cannot
        fs = buildings(b, kind)
        top = max((i["level"] for i in fs), default=0)
        cap = merge_cap(b, kind)
        if (not cap or top < cap) and len(fs) >= 2:
            # a training factory cannot merge, and the batches end one by one: training each as it comes free
            # keeps a pair from ever being idle together. Below the 合成 cap (or with the cap unread) nothing trains:
            # let them all run out, merge up, then train
            log(f"tools: train {kind}: held, lv{top} can merge up to lv{cap}")
            continue
        idle = [i for i in fs if i["idle"] and i["level"] == top]
        if not idle:
            continue
        # 批量训练 fills every idle queue, lower ones too: a lower one would train instead of merging (or train
        # units that never find a partner), so with one idle each best-level factory is trained by hand
        lower_idle = any(i["idle"] and i["level"] < top for i in fs)
        if not lower_idle and quick_train(b, kind, top):
            made += len(idle)
            continue
        for f in idle:
            btn = train_button(b, kind, f)
            if not btn:
                log(f"tools: train {kind} lv{f['level']}: no produce button")
                continue
            for _ in range(4):
                b.click(*btn, wait=0.6)
            if gold_short(b) and not coins_opened:
                coins_opened = True
                if open_coin_box(b):
                    btn = train_button(b, kind, f)
                    for _ in range(4 if btn else 0):
                        b.click(*btn, wait=0.6)
            made += 1
            b.close_popups()
    log(f"tools: train: {made} buildings queued")


FREE_TRAIN_JS = """(() => {
  // trainings that finish at once: 智能训练's (30 within 2 minutes of use, less the ones done) plus hero and skin buffs
  let D = null; for (const n of ['GameData', 'DataCenter', 'DATA']) { try { const x = __require(n); if (x.DATA) { D = x.DATA; break; } } catch (e) {} }
  return D ? D.UserData.getFreeArmyBuildAmt() : null;
})()"""
SMART_DRY = 2              # a kind is dropped after this many of its factories in a row made nothing
SMART_WINDOW = 110          # seconds of the skill's 2 minutes spent training; the rest is slack for the last tap


def free_trains(b):
    return b.p.call("Runtime.evaluate", expression=FREE_TRAIN_JS, returnByValue=True)["result"].get("value") or 0


def train_button(b, kind, f):
    """Select factory f (panned into view) and find its train button (ProductingNode, paid with gold; VipArmyNode
    beside it is the paid offer). The button's spot, or None."""
    b.close_popups()
    f, _ = pan_pair_into_view(b, kind, f, f)
    if not f:
        return None
    for _ in range(2):              # a tap on an already selected building deselects it
        b.click(int(f["x"]) + 3, int(f["y"]) + 15, wait=1.0)
        btn = ui_button(b, "ProductingNode", (f["x"], f["y"]))
        if btn:
            return btn
    return None


def train_capped(b):
    """After 智能训练: one unit queued in every idle factory that stands on its kind's merge cap (it can merge no
    further), tanks first. Training is slow; one each is about done when the skill comes back 12 h later (the player)."""
    queued, opened = Counter(), False
    for kind in FACTORY.values():
        fs = buildings(b, kind)
        cap = merge_cap(b, kind)
        for f in [i for i in fs if cap and i["level"] >= cap and i["idle"]]:
            btn = train_button(b, kind, f)
            if btn:
                b.click(*btn, wait=0.8)
                if gold_short(b) and not opened:
                    opened = True
                    if open_coin_box(b) and (btn := train_button(b, kind, f)):
                        b.click(*btn, wait=0.8)
                queued[kind] += 1
    b.close_popups()
    log(f"smart train: queued one each in capped factories {dict(queued)}")


def train_top(b, kind, keep=0):
    """The page's 造兵 for one factory kind: one unit in every idle factory on the kind's best level now (the player:
    a busy one or a lower one is left alone, so ten at the top with seven training queue three). keep: idle ones left
    untouched (补齐 keeps one for the player's 快速制造). Returns the note the page shows when the job ends."""
    fs = buildings(b, kind)
    top = max((f["level"] for f in fs), default=0)
    all_idle = [i for i in fs if i["level"] == top and i["idle"]]
    idle = all_idle[:max(0, len(all_idle) - keep)]
    pressed, opened = set(), False
    for f in idle:
        btn = train_button(b, kind, f)
        if btn:
            b.click(*btn, wait=0.8)
            pressed.add(f["id"])
            if gold_short(b):
                if opened or not open_coin_box(b):
                    break
                opened = True               # this one and the rest are trained after the 金币砰砰宝箱
                if btn := train_button(b, kind, f):
                    b.click(*btn, wait=0.8)
    b.close_popups()
    # count by data, not presses: a press short of gold (or on a popup) queues nothing
    queued = 0
    for _ in range(6):                  # the last press waits for the server's answer
        queued = sum(f["id"] in pressed and not f["idle"] for f in buildings(b, kind))
        if queued >= len(pressed):
            break
        time.sleep(0.25)
    at_top = sum(f["level"] == top for f in fs)
    log(f"tools: train {kind}: queued {queued} of {len(idle)} idle, {at_top} at lv{top}")
    kept = f"，留 {len(all_idle) - len(idle)} 座" if keep else ""
    return f"造了 {queued} 个（{top} 级 {at_top} 座，空闲 {len(all_idle)} 座{kept}）"


def store_free(kind):
    """Free room in the kind's store (车库、船坞、机场) at the last store_merge (each round merges the stores), or None
    when not read yet. smart_train does not merge them first: that pans the 秘密武器 button off the map."""
    room = scene.store_room.get(STORE[kind])
    return sum(c - u for u, c in room) if room else None


def smart_kinds(tops):
    """The kinds to train in: only those whose factories stand on the highest level any kind has (the player: a kind
    a level behind is not trained, however empty its store). Of those, a kind whose store is full (or not read since
    the bot started) gives way to one with room; when none has room they all train (the player: the 55级 兵工厂 were
    built to train), unless a store is not read yet: then none, and smart_train keeps the skill for the next round.
    The one with the most free room first. A kind that makes nothing is dropped after SMART_DRY factories."""
    best = max(tops.values(), default=0)
    kinds = [k for k in ("战车", "船", "飞机") if best and tops[FACTORY[k]] == best]
    free = {k: store_free(k) for k in kinds}
    if any(free[k] for k in kinds):     # a full store gives way to another best-level kind, else it trains anyway
        kinds = [k for k in kinds if free[k]]
    elif None in free.values():         # a store not read since the start may have room: the round's expand reads it
        kinds = []
    kinds = sorted(kinds, key=lambda k: -(free[k] or 0))
    log(f"smart train: kinds {kinds}, levels {tops}, store room {free}")
    return [FACTORY[k] for k in kinds]


def smart_train(b):
    """秘密武器 智能训练 (skill 1, every 12 h): for 2 minutes up to 30 trainings finish at once. Each tap on a factory's
    train button (ProductingNode, gold) then makes one unit at once, even with its queue full (the game's
    OnClickProductOrHarvest lets a tap through while free_trains counts some left); the unit stands on a free tile
    by the factory, else goes into its store. Only factories on their kind's best level train (the player: most per
    tap and per tile), in the kinds smart_kinds picks, idle ones before busy ones. Taps go on while a tap still uses
    a free training; then the troops are merged and train_capped queues the capped factories. With no kind picked the
    skill is kept: after a start the round's expand reads the stores, and the next round uses it."""
    if not scene.skill_ready(b, 1):
        return
    tops = {k: max((i["level"] for i in buildings(b, k)), default=0) for k in FACTORY.values()}
    kinds = smart_kinds(tops)
    if not kinds:
        return log("smart train: no kind to train, skill kept")
    s = scene.secret_skill(b, 1)
    if not s:
        return b.close_popups()
    b.click(s["x"], s["y"], wait=1.0)
    ok = None
    for _ in range(8):          # PlayerSkillController asks in the TipsLayer ConfirmPanel (使用【智能训练】…)
        ok = delete_confirm(b, "智能训练")
        if ok:
            break
        time.sleep(0.25)
    if not ok:
        log(f"smart train: no confirm box ({scene.tips(b)[:60]!r}), skill kept")
        return b.close_popups()
    b.click(ok["x"], ok["y"], wait=1.0)
    end = time.time() + SMART_WINDOW
    for _ in range(20):         # free_trains counts only once DATA.ServerTime (whole seconds) reaches the skill's start
        if free_trains(b) > 0:
            break
        time.sleep(0.5)
    made = Counter()
    seen = free_trains(b)         # the player: rather tap too much than not at all, so a 0 here stops nothing
    log(f"smart train: skill used, {seen} free")
    for kind in kinds:
        fs = buildings(b, kind)
        top = tops[kind]
        dry = 0                 # factories in a row whose taps made nothing: the kind's store and tiles are full
        for f in sorted((i for i in fs if i["level"] == top), key=lambda i: not i["idle"]):
            if time.time() >= end or (seen and free_trains(b) <= 0):
                break
            if dry >= SMART_DRY:
                log(f"smart train: {kind} made nothing on {dry} factories, next kind")
                break
            btn = train_button(b, kind, f)
            if not btn:
                continue
            before = made[kind]
            misses = 0
            while time.time() < end and misses < 3:
                left = free_trains(b)
                seen = seen or left
                if seen and left <= 0:
                    break
                b.click(*btn, wait=0.6)
                for _ in range(6):          # the next tap waits for the server's answer (_netBack)
                    if free_trains(b) < left:
                        break
                    time.sleep(0.25)
                if free_trains(b) < left:
                    made[kind] += 1
                    misses = 0
                    continue
                misses += 1                 # no tile or store room, short of gold, a popup, or the count not yet up
                log(f"smart train: {kind} lv{top} tap used nothing ({misses}): {scene.tips(b)[:60]!r}")
            dry = dry + 1 if made[kind] == before else 0
    b.close_popups()
    log(f"smart train: made {dict(made)} at once, {free_trains(b)} free left")
    if made:
        merge_troops(b, tuple(k for k, v in FACTORY.items() if v in made))
    train_capped(b)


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

    def allowed(lv):
        return lv not in capped and (cap is None or lv < cap or (lv == cap and not probed))

    for _ in range(60):
        if merged >= limit:
            break
        everything = buildings(b, kind)
        items = [i for i in everything if only is None or i["id"] in only]
        mid = centre(everything)
        plan = []
        for lv in sorted(filter(allowed, {i["level"] for i in items}), reverse=True):   # highest level first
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
  // the game's own ConfirmPanel (删除此部队, 删除此建筑, 智能训练, 一键合成): the panel's text, when it shows with its 确定
  const p = cc.find('UICanvas/TipsLayer/ConfirmPanel');
  if (!p || !p.activeInHierarchy) return null;
  const y = p.getComponentsInChildren(cc.Button).find(b => b.node.name === 'button_yes' && b.node.activeInHierarchy);
  return y ? p.getComponentsInChildren(cc.Label).map(l => l.string).join(' ') : null;
})()"""


def delete_confirm(b, what):
    """The 确定 of the game's ConfirmPanel when its text says what (删除此部队, 删除此建筑, 智能训练) and names nothing paid;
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


PRUNE_GAP = 3       # a lone one is deleted only this many levels or more under its kind's best: rebuilding costs a lot


def prune_singles(b, kind):
    """Delete a 金矿 alone on a level under the build level (a 4-into-1 batch's less 2): nothing can ever pair with
    it, and PRUNE_GAP or more under the best. One at or above the build level is raised by fill_single instead.
    Only while the kind keeps its minimum (设置) without it."""
    if not b.on("prune"):          # 设置 删除配不上对的兵和建筑, off by default: a rebuild costs a lot (the player)
        return 0
    items = buildings(b, kind)
    count = Counter(i["level"] for i in items)
    top = max(count, default=0)
    lone = [i for i in items if count[i["level"]] == 1 and i["level"] < new_level(kind)
            and i["level"] <= top - PRUNE_GAP and free(kind, i)]
    gone = 0
    for i in sorted(lone, key=lambda i: i["level"]):
        if len(items) - gone - 1 < setting(b, kind):
            break
        gone += delete_building(b, kind, i)
    if lone:
        log(f"tools: prune {kind}: deleted {gone} of {[i['level'] for i in lone]}, new ones are built at lv{new_level(kind)}")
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
    with no partner on their level (training ones count) and PRUNE_GAP or more under the best: a lone one trains
    troops that never pair with the best ones. A pair stays and merges up, past the minimum if so."""
    if not b.on("prune"):          # 设置 删除配不上对的兵和建筑, off by default: a rebuild costs a lot (the player)
        return 0
    fs = buildings(b, kind)
    count = Counter(i["level"] for i in fs)
    top = max(count, default=0)
    if count[top] < setting(b, kind):
        return 0
    low = sorted((i for i in fs if i["level"] <= top - PRUNE_GAP and count[i["level"]] == 1 and free(kind, i)),
                 key=lambda i: i["level"])
    gone = sum(1 for i in low if delete_building(b, kind, i))
    if low:
        log(f"tools: prune {kind}: deleted {gone} of {[i['level'] for i in low]}, best lv{top}")
    return gone


FACTORY = {"战车": "兵工厂", "船": "造船厂", "飞机": "飞机厂"}
STORE = {"战车": scene.STORES["车库"], "船": scene.STORES["船坞"], "飞机": scene.STORES["机场"]}     # where each troop kind is stored and merged
TRAINS = set(FACTORY.values())          # buildings that train troops


def lone_levels(levels, floor, gap=PRUNE_GAP):
    """The levels whose unit will never find a partner: alone on its level, below floor (what the factories train;
    new units come at the factory's level), and gap or more levels under the best. Shared by prune on the ground
    and scene.store_prune in the 车库/船坞/机场."""
    count, top = Counter(levels), max(levels)
    return {lv for lv, n in count.items() if n == 1 and lv < floor and lv <= top - gap}


def prune(b, kind):
    """Delete units on the ground that will never find a partner (lone_levels)."""
    if not b.on("prune"):          # 设置 删除配不上对的兵和建筑, off by default: a rebuild costs a lot (the player)
        return 0
    units = buildings(b, kind)
    made = [i["level"] for i in buildings(b, FACTORY[kind])]
    if not units or not made:
        return 0
    lone = lone_levels([i["level"] for i in units], min(made))
    doomed = [i for i in units if i["level"] in lone]
    gone = sum(1 for i in sorted(doomed, key=lambda i: i["level"]) if delete_unit(b, kind, i))
    log(f"tools: prune {kind}: deleted {gone} of {[i['level'] for i in doomed]}")
    return gone


def clean(b, kind):
    """Merge a troop kind, then delete what can never merge (merging again when any went). Where the troops stand is
    left to the player."""
    merge_kind(b, kind)
    if prune(b, kind):
        merge_kind(b, kind)


def built_level(kind, lv=None):
    """Level a 4-into-1 batch of kind ends at, kept in merge_caps.json as "4合1:<kind>"; learnt from the level
    fill_single's new ones stand at, plus their two merges, at every batch (it rises with tech)."""
    caps = load_caps()
    if lv is None:
        return caps.get("4合1:" + kind, 0)
    caps["4合1:" + kind] = lv
    json.dump(caps, open(CAPS, "w"), ensure_ascii=False)


def new_level(kind):
    """Level a freshly built one of kind stands at: a 4-into-1 batch's (built_level) less its two merges."""
    return built_level(kind) - 2


def fill_single(b, kind, rounds=3):
    """A building alone on a level under the kind's best: build batches until one of them reaches its level, then
    merge the two. A batch is 4-into-1; one just above the build level takes a smaller one (2 into 1 for one
    level up), so a lone one left by the last batch is raised too (the player: merge it, never delete it).
    Skipped when it is under the build level itself."""
    for _ in range(rounds):
        items = buildings(b, kind)
        count = Counter(i["level"] for i in items)
        top = max(count) if count else 0
        singles = [next(i for i in items if i["level"] == lv)
                   for lv in sorted(lv for lv, n in count.items() if n == 1 and lv < top)]
        lone = None
        for i in singles:               # one that cannot be filled is skipped, the higher ones are still tried
            if new_level(kind) > i["level"]:
                log(f"tools: {kind} lv{i['level']} alone: under the build level lv{new_level(kind)}, cannot pair it")
            elif not free(kind, i):
                log(f"tools: {kind} lv{i['level']} alone but training, not filling it now")
            else:
                lone = i
                break
        if not lone:
            return
        lv, lone = lone["level"], lone["id"]
        n = min(4, 2 ** (lv - new_level(kind)))     # 2**k new ones merge into one k levels up
        mine = set()
        for _ in range(4):
            new = build_batch(b, kind, n)
            if not new:
                return
            made = min((i["level"] for i in buildings(b, kind) if i["id"] in new), default=None)
            if made is not None and made != new_level(kind):       # tech raised it: n is worked out from it
                built_level(kind, made + 2)
            merge_kind(b, kind, only=new)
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
    """Merge pairs and raise every lone lower one (fill_single) until all stand on the best level or nothing
    changes: no single is left under it (the player). An odd count on the best level stays: nothing is added."""
    for _ in range(12):
        before = sorted(i["level"] for i in buildings(b, kind))
        merge_kind(b, kind)
        fill_single(b, kind, rounds=1)
        after = sorted(i["level"] for i in buildings(b, kind))
        if after == before or not after or after[0] == after[-1]:
            break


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
    scene.rally_while_building(b)
    before = {i["id"] for i in buildings(b, kind)}
    count = lambda: len({i["id"] for i in buildings(b, kind)} - before)
    stalls, coins = 0, False     # short of gold: the 金币砰砰宝箱 is opened once (the player)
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
            short = "不足" in msgs or "需要金币" in msgs      # the gold dialog (UIFrameDialog2) says 需要金币以继续
            if short and not coins:
                coins = True
                close_build(b)
                if scene.COIN_BOX in scene.use_bag_items(b, coins=True):
                    stalls = 0
                    continue
            if short or any(k in msgs for k in ("探索", "上限")):
                log(f"tools: build {kind} stop: {msgs[:80]}")
                break
    close_build(b)
    new = {i["id"] for i in buildings(b, kind)} - before
    log(f"tools: built {len(new)} {kind}")
    return new


# ---- 扩建: merge up, keep each kind at its 设置 minimum ----

UPGRADE = ("金矿", *FACTORY.values())


def setting(b, key):
    """The page's 设置 value for a key of bot.CFG_ROWS. A value out of range falls back to the default."""
    _, _, default, low, top = next(r for r in bot.CFG_ROWS if r[0] == key)
    v = getattr(b, "cfg", {}).get(key)
    return v if isinstance(v, int) and low <= v <= top else default


EXPAND_BUDGET = 1500        # seconds after which expand starts no new part


def expand(b, budget=EXPAND_BUDGET):
    """The hourly building round:
    1. troops merge first, in the 车库/船坞/机场
    2. 金矿 up to its best level and at least its minimum, factories up to their minimum on their best level and the
       lower ones deleted: upgrade_kind
    The player lays the island out by hand.
    Gold only."""
    end = time.time() + budget
    scene.store_merge(b)
    for kind in UPGRADE:
        if time.time() < end:
            upgrade_kind(b, kind, end)


def mines_ready(b, levels=None):
    """金矿 stand at their minimum (设置) on their best level: upgrade_kind's goal for them, and the factories are built
    only then. A lone low one that no batch can raise is not one of the minimum, and is deleted (prune_singles) once
    PRUNE_GAP under the best. levels: the 金矿 levels, read now when None."""
    if levels is None:
        levels = [i["level"] for i in buildings(b, "金矿")]
    return levels.count(max(levels, default=0)) >= setting(b, "金矿")


def upgrade_kind(b, kind, end):
    """Merge a kind's pairs, raise the lone lower ones (fill_single) and add 4-into-1 batches, until each kind has
    its minimum on its best level (设置; 金矿: mines_ready); or nothing changes. Until 金矿 are done (mines_ready),
    factories only merge: nothing is built or deleted.
    Then the lone ones PRUNE_GAP or more under the best level are deleted (prune_factories, prune_singles). Busy
    factories sit out (training ones cannot merge) but count toward the minimum by the level their pairs reach
    (top_after_merges): nothing is built for a level they will fill."""
    if kind in TRAINS and not mines_ready(b):     # 金矿 come first (the player): factories only merge till then
        merge_kind(b, kind)
        return log(f"tools: upgrade {kind}: merge only, 金矿 not {setting(b, '金矿')} on their best level yet")
    def done(levels):
        if kind in TRAINS:
            return top_after_merges(levels) >= setting(b, kind)
        return mines_ready(b, levels)
    if kind not in TRAINS and mines_ready(b):
        # only the best 10 pay (setting): once they stand, the rest only merge, nothing is built for them (the player:
        # gold is short)
        merge_kind(b, kind)
        if mines_ready(b):
            trim_mines(b)
            return log(f"tools: upgrade {kind}: {setting(b, kind)} on the best level, merge only: "
                       f"{sorted(Counter(i['level'] for i in buildings(b, kind)).items())}")
    while True:     # ends on the deadline, when nothing changes, or when done
        before = sorted(i["level"] for i in buildings(b, kind))
        merge_kind(b, kind)
        if time.time() > end:       # the deadline stops building back, not the merge: 一键合并 merges every kind
            break
        fill_single(b, kind, rounds=6)
        if not done(sorted(i["level"] for i in buildings(b, kind))):
            grow(b, kind)
        after = sorted(i["level"] for i in buildings(b, kind))
        if after == before or done(after):
            break
    if kind in TRAINS:
        raise_low(b, kind)
        prune_factories(b, kind)
    else:
        prune_singles(b, kind)
        if mines_ready(b):
            trim_mines(b)
    log(f"tools: upgrade {kind}: {sorted(Counter(i['level'] for i in buildings(b, kind)).items())}")


def trim_mines(b):
    """金矿 are exactly their minimum (设置, 10) on the best level and nothing else (the player): only the best 10
    pay, so once they stand the lower ones and any past the minimum on the best level are deleted, before a lower
    pair merges up into an 11th."""
    items = buildings(b, "金矿")
    top = max((i["level"] for i in items), default=0)
    best = [i for i in items if i["level"] == top]
    doomed = [i for i in items if i["level"] < top] + best[setting(b, "金矿"):]
    gone = sum(1 for i in doomed if delete_building(b, "金矿", i))
    if doomed:
        log(f"tools: trim 金矿: deleted {gone} of {sorted(i['level'] for i in doomed)}, keeping "
            f"{setting(b, '金矿')} at lv{top}")


def raise_low(b, kind, rounds=8):
    """No factory under its merge cap less one (the player: 60 with the cap at 61): a pair merges, a lone one is
    raised by new batches (fill_single), and one under the build level, which no batch can reach, is deleted.
    Runs past the expand deadline: an unfinished batch left behind trains low troops. Training ones wait."""
    floor = load_caps().get(kind, 0) - 1
    for _ in range(rounds):
        merge_kind(b, kind)
        items = buildings(b, kind)
        low = [i for i in items if i["level"] < floor]
        if not low:
            return
        before = sorted(i["level"] for i in items)
        count = Counter(i["level"] for i in items)
        dead = [i for i in low if i["level"] < new_level(kind) and count[i["level"]] == 1 and free(kind, i)]
        gone = sum(1 for i in dead if delete_building(b, kind, i))
        if dead:
            log(f"tools: {kind} under lv{floor}: deleted {gone} of {[i['level'] for i in dead]}, under the build "
                f"level lv{new_level(kind)}")
        fill_single(b, kind, rounds=6)
        if sorted(i["level"] for i in buildings(b, kind)) == before:
            break
    left = sorted(i["level"] for i in buildings(b, kind) if i["level"] < floor)
    if left:
        log(f"tools: {kind} still under lv{floor}: {left}")


MERGE_REFILL_BUDGET = 300   # seconds 一键合并 may spend building factories back; expand finishes what is left


def merge_down(b):
    """Merge every pair of each building kind up to its tech cap, then build each back to its minimum on its best level
    right away (upgrade_kind): a raised cap halves the best level's count (10 金矿 of 60 into 5 of 61), and the player
    wants it filled at once, not at the next hourly expand. Factories still wait for 金矿 (mines_ready)."""
    end = time.time() + MERGE_REFILL_BUDGET
    for kind in UPGRADE:
        upgrade_kind(b, kind, end)


def merge_all(b):
    """一键合并: every building kind's pairs up to the tech cap (merge_down), every troop kind in its store."""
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


JOBS = {f"merge:{k}": (lambda b, k=k: merge_building(b, k)) for k in BUILDABLE}
JOBS.update({f"merge:{k}": (lambda b, k=k: merge_troops(b, (k,))) for k in FACTORY})
JOBS["clean:all"] = lambda b: merge_troops(b, tuple(FACTORY))
JOBS["merge:all"] = merge_all
JOBS["train:all"] = train_all
JOBS.update({f"one:{k}": (lambda b, k=k: train_top(b, k)) for k in FACTORY.values()})


def fill_kind(b, kind):
    """补齐: upgrade_kind raises the kind to 设置 on its best level (idle ones only: a training factory cannot merge).
    A factory kind (the page's 补齐 button) then trains a unit in every idle best-level one but one; the one left is
    for the player's 快速制造. 金矿 has no button: queue fill:金矿 in localStorage.twbot_job."""
    upgrade_kind(b, kind, time.time() + 3600)
    if kind in TRAINS:
        return train_top(b, kind, keep=1)


JOBS.update({f"fill:{k}": (lambda b, k=k: fill_kind(b, k)) for k in UPGRADE})
JOBS["expand:island"] = expand
JOBS.update({f"hunt5:{k}": (lambda b, k=k: scene.hunt5(b, k)) for k in scene.HUNT_TYPES})   # 打野模式 till 停止
JOBS["rally5:战锤"] = scene.rally5      # 连续战锤 till 停止
JOBS.update({f"merge2:{k}": (lambda b, k=k: merge_kind(b, k, limit=2)) for k in KINDS})        # two merges only


def run(b, job):
    fn = JOBS.get(job)
    if not fn:
        return log(f"tools: unknown job {job}")
    log(f"tools: start {job}")
    gems = b.diamonds()
    try:
        return fn(b)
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
