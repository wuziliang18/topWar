"""Cycle steps driven by the game's own scene (ui.js): which windows are open, every clickable button with its text,
red dot and screen spot. Each step reads first and clicks only what is there; waits poll the scene instead of
sleeping a fixed time. Clicks stay real mouse clicks, so the game runs its own click handling."""
import json
import os
import re
import time

import bot
from bot import D, log

UI_JS = open(os.path.join(D, "ui.js")).read()

# never pressed, whatever the step: money, diamonds, paid speed-ups and refreshes
PAID_TEXT = re.compile(r"JPY|USD|\$|¥|购买|充值|钻石|特惠|礼包|权益|刷新|加速|招募1次|招募10次")
PAID_NAME = re.compile(r"buy|pay|recharge|shop|gift|refresh|jiasu|speed|vip|charge|xingjun", re.I)
CLAIM = ("领取", "领取奖励", "一键领取", "全部领取", "免费领取", "领取全部", "点击领取", "收下", "确定", "好的")
CLOSE_NAME = re.compile(r"^(close|btnclose|btn_close|closebtn|back|btnback|btn_back|return)$", re.I)
# HUD icons the red-dot sweep never opens: the shop, first-charge and gift offers, the power ranking, and the
# bag, mail, alliance and hero icons that have their own steps
SKIP_HUD = ("giftShopNodeNew", "IconFirstCharge", "IconMainGift", "powerNode", "btnBag", "btnMail", "btnAlliance",
            "btnHero")


def read(b):
    r = b.p.call("Runtime.evaluate", expression=UI_JS, returnByValue=True)["result"].get("value")
    return json.loads(r) if r else {"wins": [], "world": False, "buttons": []}


def where(i):
    """Where a button from ui.js sits: 'map', 'hud' or 'win' (inside an open window)."""
    return "map" if i["layer"] == "map" else "hud" if i["layer"] in ("MainUIWrapper", "WorldMapUIWrapper") else "win"


def buttons(b, layer=None):
    """On-screen buttons. layer: 'win' (inside open windows), 'hud', 'map', or None for all."""
    out = []
    for i in read(b)["buttons"]:
        if not i["on"]:
            continue
        if layer is None or layer == where(i):
            out.append(i)
    return out


def safe(i):
    return not (PAID_TEXT.search(i["text"]) or PAID_NAME.search(i["name"]))


def wins(b):
    return read(b)["wins"]


def wait_change(b, before, timeout=3.0):
    """Poll until the open windows differ from before; the new list (or the old one on timeout)."""
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(0.25)
        now = wins(b)
        if now != before:
            time.sleep(0.3)             # let the window finish its opening animation
            return now
    return before


def press(b, i, wait=0.3):
    """Click a button from buttons(); returns the windows after the game reacted."""
    before = wins(b)
    b.click(i["x"], i["y"], wait=wait)
    return wait_change(b, before, 2.0)


def find(b, layer, name=None, text=None, path=None):
    for i in buttons(b, layer):
        if (name is None or i["name"] == name) and (text is None or text in i["text"]) and \
                (path is None or path in i["path"]):
            return i
    return None


def on_home_island(s):
    """No window open, not on the world map, and the build button shows."""
    return not s["wins"] and not s["world"] and any(i["name"] == "btn_Build" and i["on"] for i in s["buttons"])


def at_base(b):
    return on_home_island(read(b))


def close_popups(b):
    """Close windows from the top one down until the home island shows; True when it does."""
    for _ in range(10):
        s = read(b)
        if on_home_island(s):
            return True
        on = [i for i in s["buttons"] if i["on"]]
        # on the world map 主城 goes home whatever small popups (a city's info card) are open over it
        if s["world"] and not any(w for w in s["wins"] if w.startswith(("prefabWorldUIRadar", "UIFrameDialog"))):
            home = next((i for i in on if i["name"] == "btn_Home"), None)
            if home:
                b.click(home["x"], home["y"], wait=0.5)
                for _ in range(16):
                    if not read(b)["world"]:
                        break
                    time.sleep(0.25)
                continue
        if s["wins"] and s["wins"][-1] == "BuildingListPanel":   # the build bar has no close: a tap on open ground
            import tools
            spot = tools.bare_spot(b)
            if spot:
                b.click(*spot, wait=0.2)
                wait_change(b, s["wins"], 1.5)
                continue
        win = [i for i in on if where(i) == "win"]
        # the top window's buttons come last; its own close sits there
        close = [i for i in win if CLOSE_NAME.match(i["name"])]
        block = [i for i in win if i["name"] in ("BLOCK", "bgMask", "mask")]
        # 确定 / 好的 only when the window has no close of its own and says nothing about paying: a confirm
        # button can sit under a diamond price
        ok = [] if close else [i for i in win if i["text"] in ("确定", "好的") and safe(i)]
        if ok and PAID_TEXT.search(tips(b)):
            ok = []
        pick = (close or ok or block or [None])[-1]
        if pick:
            log(f"close popup {s['wins'][-1:]} via {pick['name']}")
            before = s["wins"]
            b.click(pick["x"], pick["y"], wait=0.2)
            wait_change(b, before, 2.0)
        else:
            for t in ("keyDown", "keyUp"):
                b.p.call("Input.dispatchKeyEvent", type=t, key="Escape", code="Escape", windowsVirtualKeyCode=27)
            time.sleep(0.8)
    log(f"ERROR not at base after closing popups: {wins(b)}")
    return False


def pan_to(b, get, box=(250, 150, 1350, 650)):
    """Drag the map until get() (a fresh {x, y} or None) is inside box. True when it is."""
    for _ in range(4):
        t = get()
        if not t:
            return False
        if box[0] < t["x"] < box[2] and box[1] < t["y"] < box[3]:
            return True
        dx = max(-500, min(500, (box[0] + box[2]) / 2 - t["x"]))
        dy = max(-280, min(280, (box[1] + box[3]) / 2 - t["y"]))
        if not drag_map(b, dx, dy):
            return False
        time.sleep(0.6)
    return False


def drag_map(b, dx, dy):
    """Pan the map by (dx, dy). The drag starts on bare ground well clear of every building: a press on a
    building picks it up and moves it instead. False when there is no such ground."""
    import tools
    everything = tools.all_buildings(b)
    start = next(((sx, sy) for sx in range(250, 1400, 50) for sy in range(180, 640, 40)
                  if all(abs(sx - j["x"]) > 90 or abs(sy - j["y"]) > 70 for j in everything)
                  and bot.on_map(sx, sy) and bot.on_map(sx + dx, sy + dy) and 0 < sx + dx < 1550), None)
    if not start:
        return False
    tools.drag(b, start, (int(start[0] + dx), int(start[1] + dy)))
    return True


def map_button(b, path):
    return next((i for i in read(b)["buttons"] if i["layer"] == "map" and path in i["path"]), None)


# ---- steps ----

def collect(b):
    """The coin bubble over the bank collects every mine at once."""
    if not pan_to(b, lambda: map_button(b, "CoinCollectNode/ItemName")):
        return log("collect: no coin bubble")
    i = map_button(b, "CoinCollectNode/ItemName")
    b.click(i["x"], i["y"], wait=0.8)
    log(f"collected {i['text']}")
    close_popups(b)


def claim_tasks(b):
    """The quest strip over the build button: claim while it shows a finished task."""
    for _ in range(6):
        q = find(b, "hud", name="desc", path="MainQuestNode")
        if not q:
            return
        prog = re.search(r"\((\d+(?:\.\d+)?[KMB]?)/(\d+(?:\.\d+)?[KMB]?)\)", q["text"].replace("（", "(").replace("）", ")"))
        if not (q["text"].startswith("领取") or (prog and prog.group(1) == prog.group(2))):
            return
        log(f"claim task: {q['text']}")
        b.click(q["x"], q["y"], wait=1.0)
        close_popups(b)


def panel_claim(b, max_steps=25):
    """Inside an open window: press free claim buttons, then visit tabs that carry a red dot."""
    claimed, dead, visited = 0, set(), set()
    for _ in range(max_steps):
        s = read(b)
        if not s["wins"]:
            break
        win = [i for i in s["buttons"] if i["on"] and where(i) == "win"]
        btn = [i for i in win if safe(i) and (i["text"].strip() in CLAIM or re.fullmatch(r"免费(\S{0,4})", i["text"].strip()))
               and (i["path"], i["x"], i["y"]) not in dead]
        if btn:
            i = btn[0]
            after = press(b, i, wait=0.6)
            again = [j for j in buttons(b, "win") if j["path"] == i["path"] and j["x"] == i["x"] and j["y"] == i["y"]
                     and j["text"] == i["text"]]
            if len(after) > len(s["wins"]):         # a reward window opened on top: dismiss only that one
                top = [j for j in buttons(b, "win") if CLOSE_NAME.match(j["name"]) or j["name"] == "BLOCK"]
                if top:
                    b.click(top[-1]["x"], top[-1]["y"], wait=0.2)
                    wait_change(b, after, 1.5)
                claimed += 1
            elif again:
                dead.add((i["path"], i["x"], i["y"]))   # still there: nothing to claim behind it
            else:
                claimed += 1
            continue
        tabs = [i for i in win if i["red"] and safe(i) and (i["path"], i["x"], i["y"]) not in visited]
        if not tabs:
            break
        visited.add((tabs[0]["path"], tabs[0]["x"], tabs[0]["y"]))
        dead = set()
        press(b, tabs[0], wait=0.6)
    return claimed


def red_dot_sweep(b):
    """HUD icons with a red dot (activities, events): open, claim what is free, close."""
    total, seen = 0, set()
    for _ in range(8):
        icons = [i for i in buttons(b, "hud") if i["red"] and i["name"] not in SKIP_HUD and safe(i)
                 and i["path"] not in seen]
        if not icons:
            break
        i = icons[0]
        seen.add(i["path"])
        after = press(b, i, wait=0.8)
        if not after:
            log(f"red dot {i['name']}: nothing opened")
            continue
        got = panel_claim(b)
        log(f"red dot {i['name']} {after[-1]}: claimed {got}")
        total += got
        close_popups(b)
    return total


def hero_recruit(b):
    """Free pulls on every recruit tab. 招募1次 / 招募10次 cost tickets and are never pressed."""
    h = find(b, "hud", name="btnHero")
    if not h or not press(b, h, wait=0.5):
        return log("hero recruit: hero list did not open")
    g = find(b, "win", name="getHeroBtn")
    if not g or "HeroRecruitPopupNew" not in press(b, g, wait=0.8):
        log("hero recruit: recruit page did not open")
        return close_popups(b)
    pulls = 0
    tabs = [i for i in buttons(b, "win") if "bottomNodes" in i["path"]]
    for t in tabs:
        b.click(t["x"], t["y"], wait=0.8)
        for _ in range(5):
            one = find(b, "win", name="button1Node")
            if not one or "免费" not in one["text"]:
                break
            after = press(b, one, wait=1.5)
            pulls += 1
            if len(after) > 1:                   # the result page sits on top of the recruit page
                close_popups_until(b, "HeroRecruitPopupNew")
    log(f"hero recruit: {pulls} free pulls")
    close_popups(b)


def close_popups_until(b, name):
    """Close windows from the top until the one named name is the top window again."""
    for _ in range(4):
        w = wins(b)
        if not w or w[-1] == name:
            return
        win = buttons(b, "win")
        close = [i for i in win if CLOSE_NAME.match(i["name"]) or i["name"] == "BLOCK"]
        if not close:
            return
        b.click(close[-1]["x"], close[-1]["y"], wait=0.2)
        wait_change(b, w, 1.5)


def use_bag_items(b, per_item=10):
    """Backpack: items with a red dot are used (使用), up to per_item each. Chips (芯片) have no 使用."""
    i = find(b, "hud", name="btnBag")
    if not i or "BagPanel" not in press(b, i, wait=0.5):
        return log("bag: did not open")
    used, done = 0, set()
    tabs = [None] + [t for t in buttons(b, "win") if "ToggleContainer/toggle" in t["path"] and t["red"]]
    for t in tabs:
        if t:
            b.click(t["x"], t["y"], wait=0.6)
        for _ in range(10):
            items = [j for j in buttons(b, "win") if j["name"] == "PropItem" and j["red"]
                     and (j["x"], j["y"]) not in done]
            if not items:
                break
            it = items[0]
            done.add((it["x"], it["y"]))
            b.click(it["x"], it["y"], wait=0.5)
            for _ in range(per_item):
                # once this item runs out the selection jumps to a neighbour (speed-ups, relocation): stop as soon
                # as the dotted item is gone from its cell or lost its dot
                if not any(j["name"] == "PropItem" and j["red"] and (j["x"], j["y"]) == (it["x"], it["y"])
                           for j in buttons(b, "win")):
                    break
                use = find(b, "win", text="使用")
                if not use or use["text"].strip() != "使用":
                    break
                press(b, use, wait=0.8)
                used += 1
                close_popups_until(b, "BagPanel")
    log(f"bag: used {used} items")
    close_popups(b)


def alliance(b):
    """联盟帮助 帮助全部 and 联盟礼物 一键领取. The alliance shop is never opened."""
    done = []
    for card, word in (("联盟帮助", "帮助全部"), ("联盟礼物", "一键领取")):
        close_popups(b)
        a = find(b, "hud", name="btnAlliance")
        if not a or "AllianceMainPanelNew" not in press(b, a, wait=0.5):
            log("alliance: panel did not open")
            break
        c = find(b, "win", text=card)
        if not c:
            continue
        press(b, c, wait=0.6)
        w = find(b, "win", text=word)
        if w and safe(w):
            press(b, w, wait=0.6)
            done.append(word)
    log(f"alliance: {done}")
    close_popups(b)


def mail(b):
    """Mail groups with a red dot: 一键领取 if there, then 全部已读."""
    m = find(b, "hud", name="btnMail")
    if not m or "NMailGroupPanel" not in press(b, m, wait=0.5):
        return close_popups(b)
    for g in [i for i in buttons(b, "win") if i["name"] == "groupItemNode" and i["red"]]:
        press(b, g, wait=0.6)
        got = []
        for word in ("一键领取", "全部已读"):
            w = find(b, "win", text=word)
            if w and safe(w):
                press(b, w, wait=0.6)
                got.append(word)
                close_popups_until(b, "NMailListPanel")
        log(f"mail {g['text'].split(' ')[0]}: {got}")
        close_popups_until(b, "NMailGroupPanel")
    close_popups(b)


def open_radar(b):
    close_popups(b)
    if not pan_to(b, lambda: map_button(b, "BtnRadar/Btn")):
        return False
    r = map_button(b, "BtnRadar/Btn")
    return "RadarMainPrefabNew2" in press(b, r, wait=0.8)


def radar(b, max_tasks=8):
    """Radar tasks: claim finished ones; 救援 / 互助 / 攻击 the rest (radar energy only).
    The power boost is pressed only while it says 免费; refresh and speed-up buttons never."""
    if not open_radar(b):
        log("radar: panel did not open")
        return close_popups(b)
    s = find(b, "win", name="scanBtn")
    if s and "免费" in s["text"]:
        press(b, s, wait=1.0)
        log("radar: free power boost")
    sent, tried = 0, set()
    for _ in range(max_tasks):
        tasks = [i for i in buttons(b, "win") if "banner/content/" in i["path"] and i["path"] not in tried
                 and (i["name"].isdigit() or i["name"] == "RadarPlayerItem")]
        tasks = [i for i in tasks if (i["path"] + i["name"]) not in tried]
        if not tasks:
            break
        t = tasks[0]
        tried.add(t["path"] + t["name"])
        tried.add(t["path"])
        press(b, t, wait=0.8)
        claim = next((i for i in buttons(b, "win") if "领取" in i["text"] and safe(i)), None)
        if claim:
            press(b, claim, wait=0.8)
            log("radar: claimed")
            close_popups_until(b, "RadarMainPrefabNew2")
            continue
        act = next((i for i in buttons(b, "win") if re.match(r"(互助|救援|攻击)", i["text"]) and safe(i)), None)
        go = find(b, "win", text="前往")
        if not act and go:
            b.click(go["x"], go["y"], wait=0.5)
            for _ in range(16):                 # the world map scrolls to the target, then its panel opens
                act = next((i for i in buttons(b, "win") if re.match(r"(互助|救援|攻击)", i["text"]) and safe(i)), None)
                if act:
                    break
                time.sleep(0.25)
        if not act:
            log(f"radar: task {t['name']} not ready")
            if not open_radar(b):
                break
            continue
        press(b, act, wait=1.0)
        if act["text"].startswith("攻击"):
            dep = find(b, "win", text="一键上阵")
            if dep:
                press(b, dep, wait=0.6)
            go = find(b, "win", text="出征")
            if go and safe(go):
                press(b, go, wait=1.0)
                sent += 1
                log("radar: attack sent")
            else:
                log("radar: no 出征 (march queue full?)")
        else:
            sent += 1
            log(f"radar: {act['text'].split(' ')[0]} sent")
        if not open_radar(b):
            break
    close_popups(b)
    return sent


TIPS_JS = r"""(() => {
  // toasts (TipNode, ArmyMergeTips ...) and the top window's text, e.g. 兵工厂合成等级上限 in the merge-cap window
  const u = cc.find('UICanvas'), out = [];
  const grab = n => { for (const l of n.getComponentsInChildren(cc.Label)) if (l.node.activeInHierarchy && l.string) out.push(l.string); };
  for (const name of ['TopLayer', 'TipNode', 'ArmyMergeTips', 'CommonAniTip', 'IconTips']) {
    const n = u && u.getChildByName(name);
    if (n && n.activeInHierarchy) grab(n);
  }
  for (const l of ['UIAlert', 'PopLayer', 'UILayer']) {
    const layer = u && u.getChildByName(l), w = layer && layer.children.filter(c => c.activeInHierarchy).pop();
    if (w) { grab(w); break; }
  }
  return out.join(' ');
})()"""


def tips(b):
    """Text of the toasts on screen and of the top window."""
    return b.p.call("Runtime.evaluate", expression=TIPS_JS, returnByValue=True)["result"].get("value") or ""
