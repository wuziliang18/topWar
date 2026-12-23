"""Cycle steps driven by the game's own scene (ui.js): which windows are open, every clickable button with its text,
red dot and screen spot. Each step reads first and clicks only what is there; waits poll the scene instead of
sleeping a fixed time. Clicks stay real mouse clicks, so the game runs its own click handling."""
import json
import os
import datetime
import re
import time

import bot
from bot import D, log

UI_JS = open(os.path.join(D, "ui.js")).read()

# money and paid offers; also refused on a bag item's confirm box (BAG_CONFIRM_BAD)
PAID_OFFER = r"JPY|USD|\$|¥|购买|充值|特惠|礼包|权益"
# never pressed, whatever the step: money, diamonds, paid speed-ups and refreshes; 矿山爆破's 开炮 costs 100 diamonds
# but its button reads only 「已完成 开炮 100」
PAID_TEXT = re.compile(PAID_OFFER + r"|钻石|刷新|加速|招募1次|招募10次|开炮")
PAID_NAME = re.compile(r"buy|pay|recharge|shop|gift|refresh|jiasu|speed|vip|charge|xingjun|autohunt", re.I)   # autohunt: 自动打野 asks for a 月卡
CLAIM = ("领取", "签到", "领取奖励", "一键领取", "全部领取", "免费领取", "领取全部", "点击领取", "收下", "确定", "好的")
CLOSE_NAME = re.compile(r"^(close|closenode|closebutton|btnclose|btn_close|closebtn|back|btnback|btn_back|return)$", re.I)
# claim buttons that carry no text: the gift box on each 帝国宝藏 report
CLAIM_PATH = ("getRewardNode/can",
              "MainUIBattleTipsNew/banner/box/btnGetReward",                        # 战斗力 milestone chest
              "prefabFinancialCenter/contentNode/1/1/nodeTop/btnGetFreeReward")     # 金融中心 每日补给's free gift
# HUD icons the red-dot sweep's loop never opens: the shop (gift_shop_free takes its one free reward), first-charge
# and gift offers, and the bag, mail, alliance and hero icons that have their own steps
SKIP_HUD = ("giftShopNodeNew", "IconFirstCharge", "IconMainGift", "btnBag", "btnMail", "btnAlliance",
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


CLOSE_NODE_JS = """((name, close) => {
  // the screen spot of an active node named like a close button (CLOSE_NAME) inside the window, when no cc.Button marks it
  let p = null; const f = n => { if (!p && n.name === name && n.activeInHierarchy) p = n; else n.children.forEach(f); };
  f(cc.director.getScene());
  if (!p) return null;
  const re = new RegExp(close, 'i');
  let c = null; const g = n => { if (!c && n.activeInHierarchy && re.test(n.name)) c = n; else n.children.forEach(g); };
  g(p);
  if (!c) return null;
  const box = c.getBoundingBoxToWorld(), w = cc.v2(box.x + box.width / 2, box.y + box.height / 2);   // its middle, whatever the anchor
  const cam = cc.Camera.findCamera(c), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), k = cam.zoomRatio * r.height / d.height;
  return {name: c.name, x: Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), y: Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)};
})(%s, %s)"""


def unlock_claim(wins, win, close):
    """The buttons to close the top window with: close, except on 解锁新兵种 (a merge reached a new unit level), whose
    领取士兵 is free from 军级 1 and comes first."""
    if wins[-1:] != ["UnlockNewArmyPanel"]:
        return close
    return [i for i in win if i["text"].strip() == "领取士兵" and safe(i)] or close


FULL_CLOSE_JS = """(() => {
  // the close button at this path (ui.js's shortened path) is wider than the screen: a backdrop that closes on a tap
  const p = %s, b = cc.find('UICanvas').getComponentsInChildren(cc.Button).find(b => {
    let n = b.node, s = n.name; while (n.parent && n.parent.name !== 'UICanvas') { n = n.parent; s = n.name + '/' + s; }
    return ('UICanvas/' + s).endsWith(p) && b.node.activeInHierarchy; });
  return !!b && b.node.getBoundingBoxToWorld().width > cc.winSize.width;
})()"""


_rally_try_until = 0.0


MARCH_DATA_JS = """(() => {
  // march queues out and in all, from the player's data: readable on the home island too, unlike the 行军 label
  const D = (__require('DataCenter').DATA || __require('DataCenter').default.DATA).UserData;
  return D.myMarchNumMAX ? [D.myMarchNum, D.myMarchNumMAX] : null;
})()"""


def queue_free(b):
    """True when a march queue is free, False when all are out, None when unreadable."""
    v = b.p.call("Runtime.evaluate", expression=MARCH_DATA_JS, returnByValue=True)["result"].get("value")
    return None if not v else v[0] < v[1]


def join_rally(b, on, kinds=None):
    """The 「xx已发起对战锤-4000集结！ 加入」 bubble by the alliance icon: 加入 → one unit (rally_march). kinds: only rallies
    whose bubble names one of them. Left alone while a radar task waits for a queue, every queue is out (the player's
    data) or its type's 队员奖励次数 are used up today; a failed try waits a minute. True when it pressed 加入."""
    global _rally_try_until
    j = next((i for i in on if "prefabAssemblyMailTips" in i["path"] and i["text"].strip() == "加入"), None)
    if not j or _radar_waiting or time.time() < max(_rally_try_until, _march_full_until):
        return False
    # the bubble sits in the HUD (MainUIWrapper), which tips() leaves out: its text comes with its own buttons
    bubble = " ".join(i["text"] for i in on if "prefabAssemblyMailTips" in i["path"])
    if kinds and not any(re.search("发起[^！!]*" + k, bubble) for k in kinds):
        return False
    if any(re.search("发起[^！!]*" + k, bubble) for k in _rally_used_up):
        return False        # its 队员奖励次数 are used up today (auto_rally): a join would only take a queue from hunting
    if queue_free(b) is False:
        return False
    _rally_try_until = time.time() + 60
    after = press(b, j, wait=1.5)
    if "NBattleMain" in after:
        # sample for the march-time check: the bubble's and the lineup panel's text, till its format is known
        log(f"rally: sample bubble={bubble[-120:]!r} panel={tips(b)[:300]!r}")
        log(f"rally: joined from the bubble, sent {rally_march(b)}")
    else:
        log(f"rally: 加入 opened {after}: {tips(b)[-80:]}")
    return True


def rally_while_building(b):
    """Between build batches, which take longer and longer: a 战锤 or 难民营 rally bubble on the home island is joined
    with one unit (the player), read first from the screen and the player's data, so nothing opens without one."""
    s = read(b)
    if on_home_island(s) and join_rally(b, [i for i in s["buttons"] if i["on"]], [k for k, _ in RALLY_REWARD_TYPES]):
        close_popups(b)


def close_popups(b):
    """Close windows from the top one down until the home island shows; True when it does. On the home island it
    also taps the alliance handshake bubble and joins a 战锤 rally from its bubble (join_rally)."""
    home_failed = set()
    for _ in range(10):
        if scene_name(b) == "RTSGame3D":      # a 精英挑战 run left half way (a restart): finish it
            log("close popups: finishing a 精英挑战 run")
            rts_run(b)
        s = read(b)
        on = [i for i in s["buttons"] if i["on"]]
        if on_home_island(s):
            # the handshake bubble by the alliance icon: members ask for help; one tap helps them all
            h = next((i for i in on if i["name"] == "fastAllianceHelpBtn"), None)
            if h:
                b.click(h["x"], h["y"], wait=0.3)
                log("alliance: helped from the handshake bubble")
            if join_rally(b, on):
                continue
            return True
        # on the world map 主城 goes home whatever small popups (a city's info card) are open over it. Not over
        # NBattleMain: 主城 does nothing there and the lineup below has to come off first
        if s["world"] and not any(w for w in s["wins"] if w.startswith(("prefabWorldUIRadar", "UIFrameDialog", "prefabMonsterSearchNew", "openBuildingViewPrefab", "TruckMainPanel", "NBattleMain", "AutoHuntSettingPanel"))):
            home = next((i for i in on if i["name"] == "btn_Home"), None)
            if home and tuple(s["wins"]) not in home_failed:
                b.click(home["x"], home["y"], wait=0.5)
                for _ in range(16):
                    if not read(b)["world"]:
                        break
                    time.sleep(0.25)
                else:       # a full-screen window (联盟领地) covers 主城: close that one below
                    home_failed.add(tuple(s["wins"]))
                continue
        if s["wins"] and s["wins"][-1] == "BuildingListPanel":   # the build bar has no close: a tap on open ground
            import tools
            spot = tools.bare_spot(b)
            if spot:
                b.click(*spot, wait=0.2)
                wait_change(b, s["wins"], 1.5)
                continue
        if s["wins"][-1:] == ["NBattleMain"] and clear_lineup(b):     # it leaves only once no unit is placed
            continue
        win = [i for i in on if where(i) == "win"]
        if s["wins"] and s["wins"][-1] == "MsgBox":     # a question box left open: say no
            no = [i for i in win if i["layer"] == "MsgBox" and i["text"] == "取消"]
            if s["wins"][-2:-1] == ["NBattleMain"] and "是否确认退出战斗" in (b.p.call(   # leaving a march screen unsent
                    "Runtime.evaluate", expression=MSGBOX_JS, returnByValue=True)["result"].get("value") or ""):
                no = [i for i in win if i["layer"] == "MsgBox" and i["text"] == "确定"]
            if no:
                log(f"close popup ['MsgBox'] via {no[-1]['text']}")
                b.click(no[-1]["x"], no[-1]["y"], wait=0.2)
                wait_change(b, s["wins"], 1.5)
                continue
        # the top window's buttons come last; its own close sits there
        close = [i for i in win if CLOSE_NAME.match(i["name"])]
        if any(i.get("top") for i in win):      # the window below's close (its btnBack) does not shut a 升级成功 on top
            close = [i for i in close if i.get("top")]
        if s["wins"][-1:] == ["NBattleMain"]:           # its back arrow, top left; BLOCK does not close it
            close = [i for i in win if i["path"].endswith("NBattleMain/ui/BattlePanel/Top/button")] or close
        close = unlock_claim(s["wins"], win, close)
        if s["wins"][-1:] == ["rewardOutPanel"] and close_reward(b):
            log("close popup ['rewardOutPanel'] via 点击继续")
            wait_change(b, s["wins"], 1.5)
            continue
        if s["wins"][-1:] == ["MineCaveHomePanel"]:     # its BLOCK tap lands on a mine slot and opens it: back out
            close = [i for i in win if i["path"].endswith("MineCaveHomePanel/title/backBtn")] or close
        if s["wins"][-1:] == ["AutoAssemlbyPanel"]:     # 自动加入: its red 关闭 (btnClose) switches the auto-join off
            close = [i for i in win if i["path"].endswith("AutoAssemlbyPanel/close")] or \
                [i for i in close if i["name"] != "btnClose"]
        if s["wins"][-1:] == ["CSMainUIPanel"]:         # 夺宝奇兵: BLOCK does nothing, only its back arrow closes it
            close = [i for i in win if i["path"].endswith("CSMainUIPanel/title/backBtn")] or close
        block = [i for i in win if i["name"] in ("BLOCK", "bgMask", "mask")]
        # 确定 / 好的 only when the window has no close of its own and says nothing about paying: a confirm
        # button can sit under a diamond price
        ok = [] if close else [i for i in win if i["text"] in ("确定", "好的") and safe(i)]
        if ok and PAID_TEXT.search(tips(b)):
            ok = []
        pick = (close or ok or block or [None])[-1]
        if not pick and s["wins"]:     # a close drawn as a plain node with a touch handler, no cc.Button (军级 VipMainPanel)
            pick = b.p.call("Runtime.evaluate", expression=CLOSE_NODE_JS % (json.dumps(s["wins"][-1]),
                            json.dumps(CLOSE_NAME.pattern)), returnByValue=True)["result"].get("value")
        # a CLOSE_NODE_JS pick has no path: it is no cc.Button, the only kind FULL_CLOSE_JS looks among
        if pick and "path" in pick and pick["name"] in ("btnClose", "close") and b.p.call(
                "Runtime.evaluate", expression=FULL_CLOSE_JS % json.dumps(pick["path"]), returnByValue=True)["result"].get("value"):
            pick = dict(pick, y=pick["y"] - 286)     # a screen-wide close (雷达 救援任务's card): its middle is the card itself
        if pick:
            log(f"close popup {s['wins'][-1:]} via {pick['name']}")
            before = s["wins"]
            # a full-screen close (the 搜索 panel's) sits under the panel at the centre: tap it beside the panel
            x = 300 if (pick["x"], pick["y"]) == (800, 447) and pick["name"] != "BLOCK" else pick["x"]
            b.click(x, pick["y"], wait=0.2)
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
    # a base packed with troops leaves little ground: look over the whole playfield, widest margin first
    start = next(((sx, sy) for mx, my in ((90, 70), (60, 45)) for sx in range(150, 1480, 25)
                  for sy in range(120, 780, 20)
                  if all(abs(sx - j["x"]) > mx or abs(sy - j["y"]) > my for j in everything)
                  and bot.on_map(sx, sy) and bot.on_map(sx + dx, sy + dy) and 0 < sx + dx < 1550), None)
    if not start:
        return False
    tools.drag(b, start, (int(start[0] + dx), int(start[1] + dy)))
    return True


def map_button(b, path):
    return next((i for i in read(b)["buttons"] if i["layer"] == "map" and path in i["path"]), None)


# ---- steps ----

COIN_JS = """(() => {
  // screen spot of the coin bubble over the bank, off screen too (read() misses it while the bank is off screen)
  let n = null;
  const walk = x => { if (n) return; if (x.name === 'ItemName' && x.parent && x.parent.name === 'CoinCollectNode'
                                         && x.parent.parent && x.parent.parent.name === 'BuildingUINode' && x.activeInHierarchy) { n = x; return; }
                      x.children.forEach(walk); };
  walk(cc.director.getScene());
  if (!n) return null;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = n.convertToWorldSpaceAR(cc.v2(0, 0));
  const k = cam.zoomRatio * r.height / d.height;
  return {x: Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), y: Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)};
})()"""


GOLD_JS = """(() => {
  // the gold held (the HUD's figure, unrounded)
  for (const n of ['GameData', 'DataCenter', 'DATA']) { try { const x = __require(n); if (x.DATA) return x.DATA.UserData._resourceData._coin; } catch (e) {} }
  return null;
})()"""


CHAT_CLAIM_JS = """(() => {
  // the claim buttons pinned at the top of the open chat (NAllianceChatTopNode, one shown at a time): 圣杯 reward,
  // 联盟聊天 reward (a member's purchase), 国王礼物 (首领向本战区发送礼物). Found as the buttons with a claim handler
  // inside those nodes (a button's clickEvents name no component in this build): [x, y, node class.handler] on screen
  const want = ['onReceiveClick', 'onReceiveGiftClick'], out = [];
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  for (const cls of ['CSGrailChatRewardNode', 'NAllianceChatRewardNode', 'NThroneKingGiftNode']) {
    for (const c of cc.director.getScene().getComponentsInChildren(cls)) {
      if (!c.node.activeInHierarchy) continue;
      for (const btn of c.node.getComponentsInChildren(cc.Button)) {
        const h = btn.interactable && btn.node.activeInHierarchy && (btn.clickEvents || []).map(e => e.handler).find(x => want.includes(x));
        if (!h) continue;
        const n = btn.node, cam = cc.Camera.findCamera(n), box = n.getBoundingBoxToWorld(), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
        const k = cam.zoomRatio * r.height / d.height;
        out.push([Math.round(r.left + r.width / 2 + (box.x + box.width / 2 - cw.x) * k),
                  Math.round(r.top + r.height / 2 - (box.y + box.height / 2 - cw.y) * k), cls + '.' + h]);
      }
    }
  }
  return out;
})()"""
CHAT_POS_JS = """(() => {
  // the chat bar at the bottom of the HUD: a plain node, a tap on it opens the chat; tapped near its top edge, since
  // a tap on a message line opens what it links to (a rally)
  const n = cc.find('UICanvas/MainUIWrapper/NMainUIVB/Bottom/chat/ChatNode');
  if (!n || !n.activeInHierarchy) return null;
  const box = n.getBoundingBoxToWorld(), w = cc.v2(box.x + box.width / 2, box.y + box.height * 0.88);
  const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), k = cam.zoomRatio * r.height / d.height;
  return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)];
})()"""


def chat_reward(b):
    """Every round: open the chat and claim what is pinned at its top (CHAT_CLAIM_JS: 圣杯 reward, 联盟聊天 reward,
    国王礼物; the player claims them by hand each morning otherwise), on the tab it opens on, then 世界 and 联盟. The
    top shows one at a time: after a claim the next one shows."""
    close_popups(b)
    at = b.p.call("Runtime.evaluate", expression=CHAT_POS_JS, returnByValue=True)["result"].get("value")
    if not at:
        return log("chat reward: chat bar not on screen")
    b.click(at[0], at[1], wait=2.0)
    got = []
    for tab in (None, "world", "alliance"):
        if tab:
            t = find(b, "win", name=tab)
            if not t:
                continue
            b.click(t["x"], t["y"], wait=1.5)
        for _ in range(6):
            pins = b.p.call("Runtime.evaluate", expression=CHAT_CLAIM_JS, returnByValue=True)["result"].get("value") or []
            if not pins:
                break
            x, y, what = pins[0]
            # a pin that cannot be claimed now (the boxes taken by others, claimed already) stays on: no reward panel
            if not {"rewardOutPanel", "CommonRewardPanel"} & set(press(b, {"x": x, "y": y}, wait=2.0)):
                break
            got.append(what)
            close_popups_until(b, "NNewChatMainPrefabV5")     # the reward panel, back to the chat
            if "NNewChatMainPrefabV5" not in wins(b):
                break
    if got:
        log(f"chat reward: claimed {got}")
    close_popups(b)


def collect(b):
    """The coin bubble over the bank collects every mine at once. The map is panned to it wherever it is: after expand
    the bank is often off screen. At the map's edge the pan stops short of the middle (the bubble at x 227): a bubble
    on screen is tapped there."""
    spot = lambda: b.p.call("Runtime.evaluate", expression=COIN_JS, returnByValue=True)["result"].get("value")
    gold = lambda: b.p.call("Runtime.evaluate", expression=GOLD_JS, returnByValue=True)["result"].get("value")
    if not spot():
        return log("collect: no coin bubble")
    for _ in range(2):
        close_popups(b)         # a window over the map takes the tap and the bubble stays uncollected
        pan_to(b, spot)
        i = map_button(b, "CoinCollectNode/ItemName")
        if not i:
            return log("collect: coin bubble could not be brought on screen")
        before = gold()
        b.click(i["x"], i["y"], wait=1.5)
        after = gold()
        if before is None or after is None or after > before:
            log(f"collected {i['text']}")
            break
        log(f"collect: tapped {i['text']}, gold did not rise ({tips(b)[-60:]})")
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


# a red 前往 is a task left to do (每日军情's 卡车争夺 row), not a tab: it leaves for the world map or a march screen
GO_TEXT = re.compile(r"^前往(查看)?$")


def claimable(i):
    t = i["text"].strip()
    return safe(i) and (t in CLAIM or re.fullmatch(r"免费(\S{0,4})", t) or i["path"].endswith(CLAIM_PATH)
                        # 超值礼包中心's free gift every 12 h: its text is 「免费奖励 +1」, or the countdown once taken
                        or (i["path"].endswith("ActivityGiftlink/193/itemself") and i["red"] and t.startswith("免费奖励")))


BP_JS = """(() => {
  // 通行证 (DoubleBpComponent) rows whose free reward is reached and not yet taken: itemState 'receive'
  const out = [], f = n => { if (!n.activeInHierarchy) return; const c = n.getComponent('DoubleBpComponent');
    if (c && c._model && c._model.itemInfos) for (const r of c._model.itemInfos)
      if ((r.normalRewardinfo || []).some(x => x.itemState === 'receive')) out.push(String(r.id));
    n.children.forEach(f); };
  f(cc.find('UICanvas'));
  return out;
})()"""


def panel_claim(b, max_steps=40):
    """Inside an open window: press free claim buttons, then visit tabs that carry a red dot. Red tabs scrolled out
    of their strip are dragged into view first."""
    claimed, dead, visited, scrolled, presses = 0, set(), set(), set(), {}
    for _ in range(max_steps):
        s = read(b)
        if not s["wins"]:
            break
        if s["wins"][-1] == "MsgBox":       # a question box may name a price: never confirmed here, close_popups says 取消
            break
        win = [i for i in s["buttons"] if i["on"] and where(i) == "win"]
        btn = [i for i in win if claimable(i) and (i["path"], i["x"], i["y"]) not in dead]
        if btn:
            i = btn[0]
            sig = [(j["path"], j["text"], j["x"], j["y"]) for j in win]
            after = press(b, i, wait=0.6)
            # the next claim can slide into the same spot (quest lists): only an unchanged window means nothing
            # happened
            again = [(j["path"], j["text"], j["x"], j["y"]) for j in buttons(b, "win")] == sig
            if len(after) > len(s["wins"]):         # a reward window opened on top: dismiss only that one
                top = [j for j in buttons(b, "win") if CLOSE_NAME.match(j["name"]) or j["name"] == "BLOCK"]
                if top:
                    b.click(top[-1]["x"], top[-1]["y"], wait=0.2)
                    wait_change(b, after, 1.5)
                claimed += 1
            else:
                key = (i["path"], i["x"], i["y"])
                presses[key] = presses.get(key, 0) + 1
                if again or presses[key] >= 5:      # nothing behind it, or a ticking label keeps the window changing
                    dead.add(key)
                if not again:
                    claimed += 1
            continue
        rows = b.p.call("Runtime.evaluate", expression=BP_JS, returnByValue=True)["result"].get("value") or []
        cells = [i for i in s["buttons"] if where(i) == "win" and i["path"].endswith("/root/btns/0")
                 and i["path"].split("/")[-4] in rows and (i["path"], i["x"], i["y"]) not in dead]
        if cells:     # 通行证 rows: the free column's cell claims a reached score; the other two columns sell gifts
            i = cells[0]
            dead.add((i["path"], i["x"], i["y"]))
            if not i["on"] and not scroll_into_view(b, i, win):
                continue
            i = next((j for j in buttons(b, "win") if j["path"] == i["path"]), i)
            after = press(b, i, wait=1.0)
            if "rewardOutPanel" in after:
                claimed += 1
            close_popups_until(b, s["wins"][-1])
            continue
        boxes = [i for i in win if i["name"] in ("box", "boxNode") and (i["path"], i["x"], i["y"], i["text"]) not in dead]
        if boxes:       # score chests (新手锦标赛, 联盟对决): no red dot, a tap claims one that is reached, else shows its contents
            i = boxes[0]
            dead.add((i["path"], i["x"], i["y"], i["text"]))
            after = press(b, i, wait=1.0)
            if "rewardOutPanel" in after:
                claimed += 1
            close_popups_until(b, s["wins"][-1])
            continue
        tabs = [i for i in win if i["red"] and safe(i) and not GO_TEXT.match(i["text"].strip())
                and (i["path"], i["x"], i["y"]) not in visited]
        if not tabs:
            hidden = [i for i in s["buttons"] if i.get("clip") and i["red"] and where(i) == "win" and safe(i)
                      and not GO_TEXT.match(i["text"].strip()) and i["path"] not in scrolled]
            if not hidden or not scroll_into_view(b, hidden[0], win):
                break
            scrolled.add(hidden[0]["path"])
            continue
        visited.add((tabs[0]["path"], tabs[0]["x"], tabs[0]["y"]))
        dead = set()
        if "rewardOutPanel" in press(b, tabs[0], wait=0.8):     # a red cell that claims on tap (好礼连连看's medals)
            claimed += 1
            close_popups_until(b, s["wins"][-1])
    return claimed


def scroll_into_view(b, i, win):
    """Drag the strip that holds i (a tab scrolled out of view) until i comes in. Its visible siblings show where the
    strip is; with none on screen there is nowhere safe to start the drag."""
    folder = i["path"].rsplit("/", 1)[0]
    near = [j for j in win if j["path"].rsplit("/", 1)[0] == folder]
    if not near:
        return False
    import tools
    for _ in range(3):
        cx, cy = sum(j["x"] for j in near) / len(near), sum(j["y"] for j in near) / len(near)
        d = max(-400, min(400, i["x"] - cx))
        dy = max(-300, min(300, i["y"] - cy)) if abs(i["y"] - cy) > abs(i["x"] - cx) else 0
        tools.drag(b, (int(cx), int(cy)), (int(cx - (0 if dy else d)), int(cy - dy)))
        time.sleep(0.8)
        now = [j for j in buttons(b, "win") if j["path"] == i["path"]]
        if now:
            return True
        near = [j for j in buttons(b, "win") if j["path"].rsplit("/", 1)[0] == folder] or near
        i = next((j for j in read(b)["buttons"] if j["path"] == i["path"]), i)
    return False


VIP_JS = """(() => {
  // 军级 (VIP) under the player's head: a plain node, no cc.Button. dot: its red dot (the daily chest is ready)
  const n = cc.find('UICanvas/MainUIWrapper/NMainUIVB/Top/mainTopNode/topnode1/vipNode/vipNode');
  if (!n || !n.activeInHierarchy) return null;
  const dot = n.getChildByName('hongdian');
  const box = n.getBoundingBoxToWorld(), w = cc.v2(box.x + box.width / 2, box.y + box.height / 2);
  const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), k = cam.zoomRatio * r.height / d.height;
  return {dot: !!(dot && dot.activeInHierarchy),
          x: Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), y: Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)};
})()"""
SHOP_ICON_JS = """(() => {
  // 军级商店 on the 军级 page: shopIcon, a plain node with a touch handler
  const n = cc.find('UICanvas/PopLayer/VipMainPanel/bg_ShopPanel/bg/upItem/vipUpItem/shopIcon');
  if (!n || !n.activeInHierarchy) return null;
  const box = n.getBoundingBoxToWorld(), w = cc.v2(box.x + box.width / 2, box.y + box.height / 2);
  const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), k = cam.zoomRatio * r.height / d.height;
  return {x: Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), y: Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)};
})()"""
VIP_EVERY = 4 * 3600    # the shop's free items reset daily or weekly; the chest's red dot is checked every round
_vip_last = 0.0


def vip_chest(b):
    """军级: the daily chest (btnReward, top right of VipMainPanel) when the badge shows its red dot, and every few
    hours 军级商店 (金融中心): its free items (免费领取) and 每日补给's free gift. The page's 先锋礼包 and the shop's
    other goods cost money or diamonds: only free claims are pressed."""
    global _vip_last
    v = b.p.call("Runtime.evaluate", expression=VIP_JS, returnByValue=True)["result"].get("value")
    shop = time.time() - _vip_last >= VIP_EVERY
    if not v or not (v["dot"] or shop):
        return 0
    b.click(v["x"], v["y"], wait=1.5)
    if "VipMainPanel" not in wins(b):
        return close_popups(b) and 0
    got = 0
    r = find(b, "win", name="btnReward")
    if r and r["red"]:
        press(b, r, wait=1.5)
        close_popups_until(b, "VipMainPanel")
        got = 1
    if shop:
        _vip_last = time.time()
        s = b.p.call("Runtime.evaluate", expression=SHOP_ICON_JS, returnByValue=True)["result"].get("value")
        if s:
            b.click(s["x"], s["y"], wait=1.5)
            if "prefabFinancialCenter" in wins(b):
                got += panel_claim(b, max_steps=15)
    log(f"red dot 军级: claimed {got}")
    close_popups(b)
    return got


GIFT_SHOP_EVERY = 4 * 3600
_gift_shop_last = 0.0


def gift_shop_free(b):
    """礼包商城 (giftShopNodeNew, skipped by the sweep: its 成长基金 dot stays up for the paid fund): every few hours,
    特惠礼包's 免费奖励 (detailBtn2) when it shows a red dot. Nothing else in it is pressed."""
    global _gift_shop_last
    if time.time() - _gift_shop_last < GIFT_SHOP_EVERY:
        return 0
    icon = next((i for i in buttons(b, "hud") if i["name"] == "giftShopNodeNew" and i["red"]), None)
    if not icon:
        return 0
    _gift_shop_last = time.time()
    if "prefabGiftShop" not in press(b, icon, wait=2.0):
        return close_popups(b) and 0
    free = next((i for i in buttons(b, "win") if i["path"].endswith("bgtop_PreferentialGift/detailBtn2") and i["red"]
                 and i["text"].strip().startswith("免费") and safe(i)), None)
    if free:
        press(b, free, wait=1.5)
    log(f"red dot 礼包商城: claimed {int(bool(free))}")
    close_popups(b)
    return int(bool(free))


def red_dot_sweep(b):
    """HUD icons with a red dot (activities, events): open, claim what is free, close."""
    total, seen = vip_chest(b) + gift_shop_free(b), set()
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
        time.sleep(1.5)     # the tab strip's red dots come up a moment after the window (常规活动 missed 韦德的礼物)
        got = panel_claim(b)
        log(f"red dot {i['name']} {after[-1]}: claimed {got}")
        total += got
        close_popups(b)
    return total


def open_academy(b):
    """军官院校 (its list: 见习军官 cell0, 兵种克制 cell2). Its map button often sits off the screen's top edge, so it is
    looked up among the off-screen buttons too (map_button) and panned in."""
    get = lambda: map_button(b, "ProfessionTalentBtn")
    if not get() or not pan_to(b, get):
        return False
    i = get()
    b.click(i["x"], i["y"], wait=1.5)
    return "ProfessionTalentMainNew" in wins(b)


TALENT_EVERY = 600
_talent_last = 0.0


def talent(b):
    """职业天赋 (见习军官): one study runs at a time. Each round opens the tree and taps the nodes in order until one
    offers 研究 (gold), presses it and leaves; a study still running or a locked node offers nothing. 立即研究 and
    立即完成 cost diamonds and are never pressed."""
    global _talent_last
    if time.time() - _talent_last < TALENT_EVERY:
        return
    _talent_last = time.time()
    if not open_academy(b):
        return log("talent: button not on the map")
    cell = find(b, "win", name="cell0")
    if not cell or "学习" not in cell["text"]:
        return close_popups(b)
    b.click(cell["x"], cell["y"], wait=1.5)
    nodes = sorted((j for j in buttons(b, "win") if "/baseNode/" in j["path"] and j["path"].split("/")[-1] in ("bg", "learning")),
                   key=lambda j: j["y"])
    done = None
    for n in nodes:
        b.click(n["x"], n["y"], wait=1.2)
        go = find(b, "win", name="studyBtn")
        if go and go["text"].startswith("研究") and go["on"]:
            press(b, go, wait=1.0)
            done = n["path"].split("/")[-2]
            break
        if find(b, "win", name="finishBtn"):     # a study is running: nothing else can start
            break
        close_popups_until(b, "ProfessionTalentPrefabNew")
    log(f"talent: studied {done}")
    close_popups(b)


FORMATION_EVERY = 3600
FORMATION_HEAD = 1001       # 军阵：狂鲨, the 主力's: the others (毒蝎、战鹰, open at 57级) stay under its level
TALENT_POINT = 29           # ResourceType.FormationV2TalentPoint
_formation_last = 0.0
FORMATION_JS = """(fid => {
  // 军阵 fid: [[军阵通用升级手册 needed for 升级, had], [全息图 needed for 升阶, had]]; [0, 0] at the top; null unreadable
  try {
    const F = __require('FightFormationAdvController').default.Instance, U = __require('DataCenter').DATA.UserData;
    const need = c => { const u = c && String(c.upgrade || '').split('|'); return u && u[1] ? [Number(u[1]), U.getItemAmount(Number(u[0]))] : [0, 0]; };
    return [F.checkAdvIsMaxLevel(fid) ? [0, 0] : need(F.getAdvFormationLevelConfig(fid, F.getAdvFormationLevel(fid))),
            need(F.getAdvFormationQualityLevelConfig(fid, F.getAdvFormationQuality(fid)))];
  } catch (e) { return null; }
})"""
FORMATION_LIST_JS = """((head) => {
  // the open 军阵 as {id, name, up, star}: up when its next level is the cheapest one (in 军阵通用升级手册, which all
  // share) and the bag holds it, star when its own 全息图 pay the next 升阶. Every level gives a 天赋点 whichever
  // 军阵 it is, so the cheap levels go first; none passes head's level, the one the first march takes
  // (selectDefaultAdvFormation: highest level first)
  try {
    const F = __require('FightFormationAdvController').default.Instance, U = __require('DataCenter').DATA.UserData;
    const T = __require('TableManager').TABLE, L = __require('LocalManager').LOCAL;
    const cost = c => { const u = c && String(c.upgrade || '').split('|'); return u && u[1] ? [Number(u[1]), U.getItemAmount(Number(u[0]))] : null; };
    const ids = Object.keys(F._advFormation || {}).map(Number).sort((a, b) => a - b), top = F.getAdvFormationLevel(head);
    const out = ids.map(id => {
      const lv = F.getAdvFormationLevel(id), q = cost(F.getAdvFormationQualityLevelConfig(id, F.getAdvFormationQuality(id)));
      const up = F.checkAdvIsMaxLevel(id) || (id !== head && lv >= top) ? null : cost(F.getAdvFormationLevelConfig(id, lv));
      return {id, name: L.getText(T.getTableDataById('formationV2', String(id)).name).replace(/^.*：/, ''), lv, cost: up,
              star: !!q && q[1] >= q[0]};
    });
    const best = out.filter(f => f.cost).sort((a, b) => a.cost[0] - b.cost[0])[0];
    out.forEach(f => { f.up = f === best && f.cost[1] >= f.cost[0]; });
    return out;
  } catch (e) { return null; }
})"""
FORMATION_TALENT_JS = """(() => {
  // 军阵天赋: {pts, group, x, y} for the node to 研究 next: open (its 前置 at their top), not at its own top, and the
  // 天赋点 pay its research_need; 狂鲨's tree first, row by row from the top, 陆军 (left) first in a row. Nodes with a
  // choice (进化之鲨…: getGroupIsCanChange) are the player's. x, y its screen point when the 天赋 panel shows it.
  // {pts, group: 0} before the server's list came (the panel asks for it); null when nothing can be learnt
  try {
    const F = __require('FightFormationAdvController').default.Instance, D = __require('DataCenter').DATA, T = __require('TableManager').TABLE;
    const pts = D.UserData.Resource.getResource(__POINT__);
    if (!F.isReqSeverTalent) return pts >= 6 ? {pts, group: 0} : null;
    const info = id => T.getTableDataById('formationV2_talent_info', String(id));
    const learnt = (F.serverFormationV2Talent || []).map(info);
    const c = [];
    for (const t of Object.values(T.getTableGroup('formationV2_talent_tree'))) {
      if (F.getGroupIsCanChange(t.id)) continue;
      const now = learnt.find(i => i.group === t.id), lv = now ? now.formation_talent_lv : 0;
      const row = ((F.formationTalentCfgData[t.id] || {})[1] || {})[lv];
      if (lv >= t.max_lv || !row || pts < Number(row.research_need)) continue;
      if (!F.getTalentIsActive(row.id, String(t.relation).split('|'))) continue;
      const [x, y] = String(t.position).split(';').map(Number);
      c.push({group: t.id, key: [t.id >= 2000000 ? 1 : 0, y, x]});
    }
    c.sort((a, b) => a.key[0] - b.key[0] || a.key[1] - b.key[1] || a.key[2] - b.key[2]);
    if (!c.length) return null;
    const out = {pts, group: c[0].group, x: null, y: null};
    let item = null; const f = n => { if (item) return; const s = n.name === 'FightFormationAdvTalentItem' && n.activeInHierarchy &&
      n._components.find(k => k._groupId === out.group); if (s) item = n; else n.children.forEach(f); };
    let panel = null; const g = n => { if (panel) return; if (n.name === 'FightFormationAdvTalentPanel' && n.activeInHierarchy) panel = n;
      else n.children.forEach(g); };
    g(cc.director.getScene());
    if (panel) f(panel);
    const view = panel && panel.getChildByName('New ScrollView');
    if (item && view) {
      const box = item.getBoundingBoxToWorld(), vb = view.getBoundingBoxToWorld();
      if (box.y >= vb.y && box.y + box.height <= vb.y + vb.height) {
        const w = cc.v2(box.x + box.width / 2, box.y + box.height / 2), cam = cc.Camera.findCamera(item);
        const cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), r = cc.game.canvas.getBoundingClientRect();
        const k = cam.zoomRatio * r.height / cc.view.getDesignResolutionSize().height;
        out.x = Math.round(r.left + r.width / 2 + (w.x - cw.x) * k); out.y = Math.round(r.top + r.height / 2 - (w.y - cw.y) * k);
      }
    }
    return out;
  } catch (e) { return null; }
})()""".replace("__POINT__", str(TALENT_POINT))
FORMATION_SCIENCE_JS = """(() => {
  // 军阵科技 (突击阵 … 掠翼阵, types 1-5, the lobby's nodes of the same names): the type whose next level, with every
  // item it costs in the bag, adds the most power (formationV2_science.power is the level's total) per
  // 军阵通用手册 (2800000); null when none can be paid
  try {
    const F = __require('FightFormationAdvController').default.Instance, U = __require('DataCenter').DATA.UserData;
    const rows = Object.values(__require('TableManager').TABLE.getTableGroup('formationV2_science'));
    let best = null;
    for (const t of [1, 2, 3, 4, 5]) {
      const lv = ((F._formationData[t] || {})[t] || {}).lv || 0;
      const at = n => rows.find(r => r.type === t && r.level === n), next = at(lv + 1);
      if (!next) continue;
      const cost = String(next.upgrade || '').split(',').map(x => x.split('|').map(Number)).filter(x => x[1]);
      if (!cost.length || cost.some(([id, n]) => U.getItemAmount(id) < n)) continue;
      const books = (cost.find(([id]) => id === 2800000) || [0, 1])[1];
      const gain = next.power - (lv ? (at(lv) || {}).power || 0 : 0), rate = gain / books;
      if (!best || rate > best.rate) best = {type: t, level: lv, rate};
    }
    return best;
  } catch (e) { return null; }
})()"""


def formation_show(b, name):
    """Show 军阵：name in the open NFightFormationAdvMain: 切换, then its item in the list (the list closes itself)."""
    t = find(b, "win", name="switch")
    if not t or "NFightFormationAdvMainSelect" not in press(b, t, wait=1.2):
        return False
    i = find(b, "win", name="itemNode", text=name)
    if not i:
        close_popups_until(b, "NFightFormationAdvMain")
        return False
    press(b, i, wait=1.2)
    close_popups_until(b, "NFightFormationAdvMain")
    return True


def formation_press(b, fid, k, tab, label):
    """On the shown 军阵, its tab (升级 / 升阶) and that button while FORMATION_JS says fid can pay it; the presses made."""
    ask = lambda: run_js(b, f"{FORMATION_JS}({fid})")
    t = find(b, "win", name=tab)
    if not t:
        return 0
    b.click(t["x"], t["y"], wait=1.5)
    n = 0
    for _ in range(10):
        v = ask()
        go = find(b, "win", name="study")
        if not v or not v[k][0] or v[k][1] < v[k][0] or not go or go["text"] != label:
            break
        press(b, go, wait=2.0)
        ok = next((j for j in buttons(b, "win") if j["text"] == "确定"), None)
        if ok:
            b.click(ok["x"], ok["y"], wait=1.0)
        close_popups_until(b, "NFightFormationAdvMain")
        if ask() == v:          # nothing spent: the game refused it
            break
        n += 1
        if k == 0:              # one level, then FORMATION_LIST_JS picks again (the cheapest may be another 军阵 now)
            break
    return n


def formation(b):
    """军阵 (the island's BtnFormation), every 军阵 open (狂鲨; 毒蝎、战鹰 from 57级). 升级: the 军阵通用升级手册 all
    share go to the cheapest next level, one at a time (FORMATION_LIST_JS: every level gives a 天赋点; none passes
    狂鲨). 升阶 each one its own 全息图 pay for (the player). Each press shows a result popup closed by its 确定. 专精
    is left to the player. Then 天赋: the next node FORMATION_TALENT_JS names, its 研究 while the 天赋点 last, and
    科技 (lobby): the affordable level that adds the most power per 军阵通用手册 (FORMATION_SCIENCE_JS), again until
    none can be paid (the player)."""
    global _formation_last
    if time.time() - _formation_last < FORMATION_EVERY:
        return
    _formation_last = time.time()
    fs = lambda: run_js(b, f"{FORMATION_LIST_JS}({FORMATION_HEAD})") or []
    sci = lambda: run_js(b, FORMATION_SCIENCE_JS)
    tal = lambda: run_js(b, FORMATION_TALENT_JS)
    if not any(f["up"] or f["star"] for f in fs()) and not sci() and not tal():
        return
    get = lambda: map_button(b, "BtnFormation/posNode/BtnEmpty")
    if not get() or not pan_to(b, get):
        return log("formation: button not on the map")
    i = get()
    b.click(i["x"], i["y"], wait=2.0)
    if "NFightFormationAdvMain" not in wins(b):
        return close_popups(b)
    done = []
    for f in fs():                  # 升阶 first: its own 全息图, nothing shared
        if f["star"] and formation_show(b, f["name"]):
            done += [f"{f['name']} 升阶"] * formation_press(b, f["id"], 1, "toggle1", "升阶")
    for _ in range(20):
        f = next((f for f in fs() if f["up"]), None)
        if not f or not formation_show(b, f["name"]) or not formation_press(b, f["id"], 0, "toggle3", "升级"):
            break
        done.append(f"{f['name']} {f['lv'] + 1}")
    t = tal() and find(b, "win", name="talent")
    if t and "FightFormationAdvTalentPanel" in press(b, t, wait=2.0):
        for _ in range(30):
            pick = tal()
            if not pick or not pick["group"] or pick["x"] is None:
                if pick and pick["group"]:
                    log(f"formation: 天赋 {pick['group']} not on screen")
                break
            b.click(pick["x"], pick["y"], wait=1.2)
            go = find(b, "win", name="studyBtn")
            if not go or "研究" not in go["text"]:
                break
            press(b, go, wait=1.5)
            close_popups_until(b, "FightFormationAdvTalentPanel")
            after = tal()
            if after and after["pts"] == pick["pts"]:   # nothing spent: the game refused it
                break
            done.append(f"天赋 {pick['group']}")
        close_popups_until(b, "NFightFormationAdvMain")
    names = {1: "突击阵", 2: "攻坚阵", 3: "防御阵", 4: "全御阵", 5: "掠翼阵"}
    lobby = sci() and find(b, "win", name="lobby")
    if lobby and "FightFormationAdvLobby" in press(b, lobby, wait=2.0):
        for _ in range(10):
            pick = sci()
            node = pick and find(b, "win", name=str(pick["type"]), path="FightFormationAdvLobby/content/formation/")
            if not node:
                break
            b.click(node["x"], node["y"], wait=1.2)
            go = find(b, "win", name="btnStudy")
            if not go or go["text"] != "升级":
                break
            press(b, go, wait=2.0)
            ok = next((j for j in buttons(b, "win") if j["text"] == "确定"), None)
            if ok:
                b.click(ok["x"], ok["y"], wait=1.0)
            close_popups_until(b, "FightFormationAdvLobby")
            after = sci()
            if after == pick:       # nothing spent: the game refused it
                break
            done.append(f"{names[pick['type']]} {pick['level'] + 1}")
    log(f"formation: {done or 'nothing pressed'}")
    close_popups(b)


COUNTER_EVERY = 600
_counter_last = 0.0
COUNTER_JS = r"""((what) => {
  // 兵种克制: its items with their levels and screen points (what 'items'), or the open research popup's queue line
  // and its 资源需求 amounts, had then needed (what 'pop')
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const spot = n => { const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)),
                            w = n.convertToWorldSpaceAR(cc.v2(0, 0)), k = cam.zoomRatio * r.height / d.height;
                      return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)]; };
  const all = (n, test, out) => { if (test(n)) out.push(n); n.children.forEach(c => all(c, test, out)); return out; };
  const one = name => all(cc.director.getScene(), n => n.name === name && n.activeInHierarchy, [])[0];
  const text = (n, name) => all(n, c => c.name === name && c.activeInHierarchy, []).map(c => (c.getComponent(cc.Label) || {}).string || '');
  if (what === 'items') {
    const v = one('ArmyEquipDefaultView');
    return v ? all(v, n => n.name.startsWith('ItemNode_') && n.activeInHierarchy, []).map(n => ({
      name: text(n, 'nameLabel')[0], level: parseInt(text(n, 'levelLabel')[0]) || 0, xy: spot(n)})) : null;
  }
  const p = one('ArmyEquipUpgradePopup');
  return p ? {queue: text(p, 'cdLabel')[0] || '', amounts: text(p, 'nummain')} : null;
})(%s)"""


def counter_study(b):
    """兵种克制 (军官院校): one research queue. When it is free the items are tried from the lowest level up (ties in
    list order), and the first whose every 资源需求 line is covered is studied with 研究克制, paid in resources;
    立即研究 costs diamonds and is never pressed."""
    global _counter_last
    if time.time() - _counter_last < COUNTER_EVERY:
        return
    _counter_last = time.time()
    if not open_academy(b):
        return log("counter: button not on the map")
    cell = find(b, "win", name="cell2")
    if not cell or "兵种克制" not in cell["text"]:
        log("counter: 兵种克制 not in 军官院校")
        return close_popups(b)
    b.click(cell["x"], cell["y"], wait=1.5)
    js = lambda what: b.p.call("Runtime.evaluate", expression=COUNTER_JS % json.dumps(what),
                               returnByValue=True)["result"].get("value")
    items = js("items") or []
    done, why = None, "no item"
    for it in sorted(items, key=lambda it: it["level"]):
        b.click(*it["xy"], wait=1.5)
        pop = js("pop")
        if not pop:
            why = f"{it['name']} did not open"
            continue
        if "空闲" not in pop["queue"]:
            why = f"queue busy ({pop['queue']})"
            break
        a = pop["amounts"]
        enough = len(a) >= 2 and all(power(a[k]) >= power(a[k + 1].lstrip("/")) for k in range(0, len(a) - 1, 2))
        go = find(b, "win", name="upgradeButton")
        if go and go["text"].startswith("研究克制") and go["on"] and enough:
            press(b, go, wait=1.0)
            done = f"{it['name']} lv{it['level'] + 1}"
            break
        why = f"{it['name']}: {' '.join(a) or 'no cost'}{'' if go else ', no 研究克制'}"
        close_popups_until(b, "ArmyEquipDefaultView")
    log(f"counter: studied {done}" if done else f"counter: nothing studied, {why}")
    close_popups(b)


DONATE_EVERY = 1800         # 10 gold donations, then a cooldown of about half an hour
_donate_last = 0.0
GOLD_DONATE_JS = """(() => {
  // the 捐献 button paid in gold: two buyButton share the name, the other one costs diamonds
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const b = cc.find('UICanvas/PopLayer').getComponentsInChildren(cc.Button).find(b => b.node.activeInHierarchy
    && b.node.name === 'buyButton' && /^[0-9.]+[KMBT]$/.test((b.node.getComponentsInChildren(cc.Label)[1] || {}).string || ''));
  if (!b) return null;
  const n = b.node, cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
  const w = n.convertToWorldSpaceAR(cc.v2(0, 0)), k = cam.zoomRatio * r.height / d.height;
  return JSON.stringify([Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)]);
})()"""


def alliance_donate(b):
    """联盟科技 捐献 with gold, 10 a time (a 悬赏任务 and alliance points). The tech with the 荐 badge takes it, else
    联盟规模 at the root; the other 捐献 button costs diamonds and is never pressed."""
    global _donate_last
    if not b.on("donate") or time.time() - _donate_last < DONATE_EVERY:      # 设置: 联盟捐金币
        return
    _donate_last = time.time()
    a = find(b, "hud", name="btnAlliance")
    if not a or "AllianceMainPanelNew" not in press(b, a, wait=1.5):
        return close_popups(b)
    tech = next((i for i in buttons(b, "win") if i["text"].startswith("联盟科技")), None)
    if not tech or "AllianceSciencePanel" not in press(b, tech, wait=1.5):
        return close_popups(b)
    b.click(*(tuijian(b, "AllianceScienceItem") or (800, 255)), wait=1.2)   # the 荐 tech, else 联盟规模 at the root
    v = b.p.call("Runtime.evaluate", expression=GOLD_DONATE_JS, returnByValue=True)["result"].get("value")
    n = 0
    if v and "AllianceSciencePopup" in wins(b):
        x, y = json.loads(v)
        for n in range(1, 11):
            b.click(x, y, wait=0.5)
            if "后可捐献" in tips(b):
                break
    log(f"alliance donate: {n} presses")
    close_popups(b)


RALLY_EVERY = 600
_rally_last = 0.0
_auto_join_on = None        # 自动加入 as last read; the panel is opened only to change it or to read its time again
_rally_read = 0.0           # the 自动加入 panel is read again this often while on, for the 队员奖励次数
RALLY_READ_EVERY = 1800
_rally_used_up = set()      # the RALLY_REWARD_TYPES whose 队员奖励次数 auto_rally last read as used up
RALLY_REWARD_TYPES = (("战锤", "checkNode/New Layout/ShareToggle"), ("难民营", "checkNode3/New Layout/refugeeToggle"))
_auto_join_until = 0.0      # when 自动加入 runs out, read off its 剩余时间: auto_rally reads the panel again by then


def auto_rally(b):
    """集结 → 自动加入, the game's own auto-join (free, 8 h a time; 战锤 and 难民营 give 队员奖励 and
    对决 points): kept on beside hunting, a join takes one soldier and a free queue. The ticked types are kept as the
    player left them, but 战锤 and 难民营 only while their 队员奖励次数 are not used up today (RALLY_REWARD_TYPES)."""
    global _rally_last, _auto_join_until, _auto_join_on, _rally_read
    if time.time() - _rally_last < RALLY_EVERY:
        return
    if _auto_join_on and time.time() < _auto_join_until and time.time() - _rally_read < RALLY_READ_EVERY:
        return
    _rally_last = _rally_read = time.time()
    a = find(b, "hud", name="btnAlliance")
    if not a or "AllianceMainPanelNew" not in press(b, a, wait=1.5):
        return close_popups(b)
    war = next((i for i in buttons(b, "win") if i["text"].endswith("战争")), None)
    if not war or "AllianceAssemlbyPop" not in press(b, war, wait=1.5):
        return close_popups(b)
    j = find(b, "win", name="Btn_join")
    if not j or "AutoAssemlbyPanel" not in press(b, j, wait=1.5):
        return close_popups(b)
    text = tips(b)
    off = "剩余时间： 未开启" in text
    # a type whose 队员奖励次数 are used up today (战锤 50/50) gives nothing more: untick it so its rallies leave the
    # queue to hunting; tick it again once the count is back under the top
    changed = []
    for kind, node in RALLY_REWARD_TYPES:
        m = re.search(kind + r"\s*队员奖励次数：\s*(\d+)/(\d+)", text)
        if m:
            (_rally_used_up.add if int(m[1]) >= int(m[2]) else _rally_used_up.discard)(kind)
        t = m and find(b, "win", path=node)
        if t and t["checked"] != (int(m[1]) < int(m[2])):
            b.click(t["x"], t["y"], wait=1.0)
            changed.append(f"{kind} {'off' if t['checked'] else 'on'} ({m[1]}/{m[2]})")
    if off or changed:
        press(b, find(b, "win", name="btnSave"), wait=1.5)
        left = re.search(r"剩余时间： (\S+)", tips(b))
        log(f"rally: 自动加入 switched on{', ' + ', '.join(changed) if changed else ''}, {left.group(1) if left else '?'} left")
    left = re.search(r"剩余时间： (\d+):(\d+):(\d+)", tips(b))
    _auto_join_until = time.time() + (int(left[1]) * 3600 + int(left[2]) * 60 + int(left[3]) if left else 0)
    _auto_join_on = bool(left)
    x = find(b, "win", name="close", path="AutoAssemlbyPanel/close")
    if x:       # its 关闭 (btnClose) switches 自动加入 off: close_popups would press that one
        press(b, x, wait=1.0)
    close_popups(b)


BUILD_DONATE_EVERY = 3600      # 遗迹 捐献 cools down for about an hour after a few presses
_build_donate_last = 0.0


SPOT_JS = """((suffix) => {
  // screen spot of the active node whose path ends with suffix, as ui.js works it out: for buttons ui.js leaves out
  // (遗迹's gold 捐献 answers a long press, its Button component is off)
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const path = n => { const p = []; for (let x = n; x && x.parent; x = x.parent) p.unshift(x.name); return p.join('/'); };
  const walk = n => { if (!n.activeInHierarchy) return null; if (path(n).endsWith(suffix)) return n;
                      for (const c of n.children) { const f = walk(c); if (f) return f; } return null; };
  const n = walk(cc.find('UICanvas'));
  if (!n) return null;
  const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = n.convertToWorldSpaceAR(cc.v2(0, 0));
  const k = cam.zoomRatio * r.height / d.height;
  return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)];
})(%s)"""


TUIJIAN_JS = """((cell, child) => {
  // the cell carrying the 荐 badge (img_tuijian) in a list of cell nodes: the screen spot of its child, or of the cell
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const t = cc.find('UICanvas').getComponentsInChildren(cc.Sprite).map(s => s.node)
    .find(n => n.name === 'img_tuijian' && n.activeInHierarchy && n.parent.name === cell);
  if (!t) return null;
  const n = (child && t.parent.getChildByName(child)) || t.parent;
  const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
  const w = n.convertToWorldSpaceAR(cc.v2((0.5 - n.anchorX) * n.width, (0.5 - n.anchorY) * n.height));
  const k = cam.zoomRatio * r.height / d.height;
  return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)];
})(%s, %s)"""


def tuijian(b, cell, child=None):
    return b.p.call("Runtime.evaluate", expression=TUIJIAN_JS % (json.dumps(cell), json.dumps(child)),
                    returnByValue=True)["result"].get("value")


def _donate_left(b):
    m = re.search(r"剩余次数：(\d+)", tips(b))
    return int(m.group(1)) if m else 0


def _donate_gold(b, path):
    """Press the gold 捐献 at path till 剩余次数 is 0 or stops falling. Its neighbour pays 钻石 (goldBtn in 联盟堡垒,
    btnDiamond in 遗迹, both 「捐献 3」) and is never pressed."""
    n, left = 0, _donate_left(b)
    for _ in range(10):
        g = b.p.call("Runtime.evaluate", expression=SPOT_JS % json.dumps(path), returnByValue=True)["result"].get("value")
        if not left or not g:
            break
        b.click(*g, wait=0.6)
        now = _donate_left(b)
        if now >= left:
            break
        n, left = n + 1, now
    return n


MECHA_DONATE_EVERY = 3 * 3600     # the free 捐献 comes back each day: looked for a few times a day
_mecha_donate_last = 0.0


def mecha_free_donate(b):
    """联盟 → 联盟活动 → 联盟机甲 → 捐献: the day's free 捐献 (AllianceBossV3DonatePanel's freeBtn, shown only while
    it is unused). Donations paid in 机甲碎片 are the player's (the player)."""
    global _mecha_donate_last
    if time.time() - _mecha_donate_last < MECHA_DONATE_EVERY:
        return
    _mecha_donate_last = time.time()
    close_popups(b)
    a = find(b, "hud", name="btnAlliance")
    if not a or "AllianceMainPanelNew" not in press(b, a, wait=1.5):
        return close_popups(b)
    act = next((i for i in buttons(b, "win") if i["text"] == "联盟活动"), None)
    boss = act and "AllianceActivityPanel" in press(b, act, wait=1.5) and \
        next((i for i in buttons(b, "win") if i["text"].startswith("联盟机甲")), None)
    d = boss and "AllianceBossV3Panel" in press(b, boss, wait=2.0) and find(b, "win", name="btnDonate")
    if d:
        press(b, d, wait=2.0)
    panel = [i for i in buttons(b, "win") if "AllianceBossV3DonatePanel" in i["path"]]     # inside UIFrameDialog2
    if not panel:
        log("mecha donate: donate panel did not open")
        return close_popups(b)
    free = next((i for i in panel if (i["name"] == "freeBtn" or "免费" in i["text"]) and safe(i)), None)
    if free:
        press(b, free, wait=1.5)
        log("mecha donate: free 捐献 done")
    else:
        log("mecha donate: free 捐献 used today")
    close_popups(b)


def alliance_build_donate(b):
    """Gold 捐献 to the alliance's 联盟堡垒 (联盟领地) and 遗迹 (联盟科技 → 遗迹): alliance points and 联盟币, paid in
    gold the base has plenty of. Each panel is opened once; each row's dialog closes back to it."""
    global _build_donate_last
    if not b.on("donate") or time.time() - _build_donate_last < BUILD_DONATE_EVERY:      # 设置: 联盟捐金币
        return
    _build_donate_last = time.time()
    done = {}
    for card, tab, row, panel, gold in (
            ("联盟领地", None, "NodeHave/btnDonate", "AllianceBuildingPanel", "New Node/coinBtn"),
            ("联盟科技", "遗迹", "AllianceFortressCellItem/Btn", "WorldSiteUpgradePopup", "btnGold/buyButton")):
        close_popups(b)
        a = find(b, "hud", name="btnAlliance")
        if not a or "AllianceMainPanelNew" not in press(b, a, wait=1.2):
            break
        c = next((i for i in buttons(b, "win") if i["text"].startswith(card)), None)
        if not c:
            continue
        base = press(b, c, wait=1.5)[-1]
        if tab:
            t = find(b, "win", name="toggle3", text=tab)
            if not t:
                continue
            press(b, t, wait=1.5)
        top = tuijian(b, "AllianceFortressCellItem", "Btn") if tab else None   # the 荐 遗迹 first: they share a cooldown
        for k in range(8):
            rows = [i for i in buttons(b, "win") if i["path"].endswith(row) and i["text"].strip() == "捐献"]
            if top:
                rows.sort(key=lambda i: abs(i["y"] - top[1]) > 5)
            if k >= len(rows):
                break
            press(b, rows[k], wait=1.5)
            if not any(panel in i["path"] for i in buttons(b, "win")):
                break
            done[f"{card}{k + 1}"] = _donate_gold(b, gold)
            close_popups_until(b, base)
            if tab:         # the 遗迹 share one cooldown: after the first (荐) one the rest show 0
                break
    log(f"alliance build donate: {done}")
    close_popups(b)


RUIN_ITEM_JS = """(() => {
  // the 遗迹道具 dialog (联盟领地 → 遗迹 → our 远古遗迹-道具 → 遗迹道具): one item a period, the rows' names, whether
  // one is taken (已领取) and the time left in the period
  const dlg = cc.find('UICanvas/PopLayer/UIFrameDialog2'), sv = dlg && dlg.getComponentsInChildren(cc.ScrollView)
    .find(v => v.node.name === 'rewardScrollView');
  if (!sv) return null;
  const text = n => n.getComponentsInChildren(cc.Label).filter(l => l.node.activeInHierarchy).map(l => l.string);
  const rows = sv.content.children.map(r => text(r));
  const left = text(dlg).find(t => /^\\d+:\\d\\d:\\d\\d$/.test(t)) || '';
  return {rows: rows.map(t => t.find(x => /[\\u4e00-\\u9fa5]/.test(x)) || ''), taken: rows.some(t => t.includes('已领取')), left};
})()"""
RUIN_ITEM_PICK = ("大体力药剂", "金币砰砰宝箱")     # the player's picks of the 遗迹道具, the first one offered: 50 体力, else gold
_ruin_item_next = 0.0           # when the 遗迹道具 is looked at again: the period's end once this one's item is taken


def ruin_item(b):
    """联盟领地 → 遗迹 → the alliance's 远古遗迹-道具 (in whichever 1/2/3级遗迹 list it shows) → 遗迹道具: claim
    the first of RUIN_ITEM_PICK it offers, one item a period. Taken already (by us or by hand): looked at again when the period ends."""
    global _ruin_item_next
    if time.time() < _ruin_item_next:
        return
    _ruin_item_next = time.time() + 3600        # not found, or the dialog not read: again in an hour
    close_popups(b)
    a = find(b, "hud", name="btnAlliance")
    if not a or "AllianceMainPanelNew" not in press(b, a, wait=1.2):
        return
    c = next((i for i in buttons(b, "win") if i["text"].startswith("联盟领地")), None)
    t = c and "AllianceTerritoryMainPanel" in press(b, c, wait=1.5) and find(b, "win", name="toggle4")
    if not t:
        return close_popups(b)
    press(b, t, wait=1.5)
    got = None
    ruin = lambda: next((i for i in buttons(b, "win") if i["name"] == "funsBtn" and "遗迹道具" in i["text"]), None)
    dialog = lambda: b.p.call("Runtime.evaluate", expression=RUIN_ITEM_JS, returnByValue=True)["result"].get("value")
    for k in ("toggle1", "toggle2", "toggle3"):
        f = ruin()
        if not f:
            lv = next((i for i in buttons(b, "win") if i["name"] == k and "FortressListsPanel" in i["path"]), None)
            if lv:
                press(b, lv, wait=1.2)
            f = ruin()
        if not f:
            continue
        press(b, f, wait=1.5)
        v = dialog()
        if not v:
            got = "遗迹道具 dialog not read"
            break
        m = re.match(r"(\d+):(\d+):(\d+)", v["left"])
        period = m and int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + 60
        if v["taken"]:
            if m:
                _ruin_item_next = time.time() + period
            got = f"taken already, next in {v['left']}"
            break
        pick = next((p for p in RUIN_ITEM_PICK if p in v["rows"]), None)
        if not pick:
            got = f"none of {RUIN_ITEM_PICK} in {v['rows']}"
            break
        path = f"/content/{v['rows'].index(pick)}/New Layout/btnReceive"
        btn = next((i for i in read(b)["buttons"] if i["path"].endswith(path)), None)
        if btn and not btn["on"]:
            scroll_into_view(b, btn, buttons(b, "win"))
            btn = next((i for i in buttons(b, "win") if i["path"].endswith(path)), None)
        if btn and btn["on"]:
            press(b, btn, wait=1.5)
            ok = find(b, "win", path="ConfirmPanel/New Layout/button_yes")     # 领取 asks to confirm the pick
            if ok:
                press(b, ok, wait=1.5)
            v2 = dialog()
            got = f"claimed {pick}" if not v2 or v2["taken"] else f"tapped {pick}, not taken"
            if m and (not v2 or v2["taken"]):
                _ruin_item_next = time.time() + period
        else:
            got = f"{pick} 领取 not on screen"
        break
    log(f"ruin item: {got or '遗迹道具 not found'}")
    close_popups(b)


BOUNTY_EVERY = 900
_bounty_last = 0.0


def bounty(b):
    """任务 → 悬赏任务: claim finished tasks, then tap the progress chests (1, 3, 6, 10 done); one not reached only
    shows its contents."""
    global _bounty_last
    if time.time() - _bounty_last < BOUNTY_EVERY:
        return
    _bounty_last = time.time()
    q = find(b, "hud", path="MainQuestNode/MainQuestNode/icon")
    if not q or "prefabQuestPanel" not in press(b, q, wait=1.5):
        return close_popups(b)
    tab = find(b, "win", name="BountyToggle")
    if not tab:
        return close_popups(b)
    b.click(tab["x"], tab["y"], wait=1.2)
    got = panel_claim(b, max_steps=12)
    tab = find(b, "win", name="BountyToggle")       # panel_claim may have moved to another red tab
    if tab:
        b.click(tab["x"], tab["y"], wait=1.2)
    for box in [i for i in buttons(b, "win") if re.search(r"progressBar/boxLayoutNode/\d$", i["path"])]:
        if "rewardOutPanel" in press(b, box, wait=1.0):
            got += 1
        close_popups_until(b, "prefabQuestPanel")
    log(f"bounty: claimed {got}")
    close_popups(b)


MARCH_WAIT = 900            # once the march queues are all out, march steps sit out this long
_march_full_until = 0.0
MARCH_JS = """(() => {
  // 行军 used/total on the world map. With no march out the game hides the label's panel (mainNode) but keeps it
  // current, so the label counts whenever myMarchNode itself is up.
  const l = cc.find('UICanvas').getComponentsInChildren(cc.Label, true).find(l => {
    if (l.node.name !== 'myMarchLabel') return false;
    let n = l.node; while (n && n.name !== 'myMarchNode') n = n.parent;
    return n && n.activeInHierarchy;
  });
  return l ? l.string : null;
})()"""


def to_world(b):
    """To the world map from the base; already there when the HUD has no btn_World."""
    w = find(b, "hud", name="btn_World")
    if w:
        b.click(w["x"], w["y"], wait=4.0)


def march_full(b):
    """True when every march queue is out (行军 3/3), or was a moment ago; then hammer, radar attacks and rallies are
    skipped instead of opening the paid AddMarchUINode offer (gather reads 行军 itself and sends as soon as a queue is
    free). Reads march_out: the world map label, else the player's data; None when neither."""
    global _march_full_until
    if time.time() < _march_full_until:
        return True
    out = march_out(b)
    if out is None:
        return None
    if out[0] >= out[1]:
        _march_full_until = time.time() + MARCH_WAIT
        log(f"march: queues full {out[0]}/{out[1]}, march steps wait {MARCH_WAIT // 60} min")
        return True
    return False


def march_refused(b):
    """The game offers AddMarchUINode (extra queues, paid) when a march finds no free queue: close it, wait."""
    global _march_full_until
    if "AddMarchUINode" in wins(b):
        _march_full_until = time.time() + MARCH_WAIT
        log("march: no free queue (AddMarchUINode), march steps wait")
        return True
    return False


# heroes for a march, slot by slot; a name not in the picker (out on a march or a dig) is skipped. 琪琪: 体力 -2 and
# attack +40% on 黑暗军团. 夜莺, 石太郎: 采集速度. MINE_KEEP are kept off 次元矿洞 digs so they are home for these.
GATHER_HEROES = ("夜莺", "石太郎")
FOOD_HEROES = ("凯特库里", "鲍勃")   # in no lineup: the 粮食 team; 凯特库里: 采集速度 (争分夺秒)
HUNT_HEROES = ("琪琪",)
MINE_KEEP = GATHER_HEROES + FOOD_HEROES + HUNT_HEROES
HERO_PICK_JS = r"""((names) => {
  // the 英雄列表 picker a NBattleMain hero slot opens: the first of names it lists, scrolled into view, where to tap
  // it, and cur when it is that slot's hero already; with none of names listed, every hero it lists and the slot's
  // current one (now)
  let dlg = null;
  const w = n => { if (!dlg && n.name === 'HeroSelectMarchPopup' && n.activeInHierarchy) dlg = n; else n.children.forEach(w); };
  w(cc.find('UICanvas'));
  if (!dlg) return null;
  const items = [], walk = n => { if (n.name === 'item' && n.parent && n.parent.name === 'nodeItemContent') items.push(n); n.children.forEach(walk); };
  walk(dlg);
  const nameOf = n => (n.getComponentsInChildren(cc.Label).find(l => l.node.name === 'name' && l.string && !/^\d+$/.test(l.string) && l.string !== '当前选择') || {}).string || '';
  const isCur = n => n.getComponentsInChildren(cc.Label).some(l => l.string === '当前选择' && l.node.activeInHierarchy);
  const listed = items.map(nameOf), at = items.findIndex(isCur), now = at >= 0 ? listed[at] : '';
  const name = names.find(x => listed.indexOf(x) >= 0);
  if (!name) return {listed, now};
  const n = items[listed.indexOf(name)];
  const cur = isCur(n);
  const sv = dlg.getComponentInChildren(cc.ScrollView), view = sv.content.parent;
  sv.stopAutoScroll();     // a drag's fling would carry the list on past the spot reckoned below
  const ny = sv.content.convertToNodeSpaceAR(n.convertToWorldSpaceAR(cc.v2(0, 0))).y;
  sv.scrollToOffset(cc.v2(0, Math.max(0, Math.min(sv.getMaxScrollOffset().y, -ny - view.height / 2))), 0);
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), p = n.convertToWorldSpaceAR(cc.v2(0, 0));
  const k = cam.zoomRatio * r.height / d.height;
  return {name, cur, x: Math.round(r.left + r.width / 2 + (p.x - cw.x) * k), y: Math.round(r.top + r.height / 2 - (p.y - cw.y) * k)};
})"""


HERO_VIEW_JS = r"""(() => {
  // the open 英雄列表 picker's list: centre x, top and bottom y of its view, and end once it is dragged to its last
  // row. It builds cells for the rows in view only, so a hero further down is not listed until the list is dragged there
  let dlg = null;
  const w = n => { if (!dlg && n.name === 'HeroSelectMarchPopup' && n.activeInHierarchy) dlg = n; else n.children.forEach(w); };
  w(cc.find('UICanvas'));
  if (!dlg) return null;
  const sv = dlg.getComponentInChildren(cc.ScrollView), v = sv.content.parent;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const cam = cc.Camera.findCamera(v), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), p = v.convertToWorldSpaceAR(cc.v2(0, 0));
  const k = cam.zoomRatio * r.height / d.height, top = r.top + r.height / 2 - (p.y - cw.y) * k - (1 - v.anchorY) * v.height * k;
  return {x: Math.round(r.left + r.width / 2 + (p.x - cw.x) * k), top: Math.round(top), bottom: Math.round(top + v.height * k),
          end: sv.getScrollOffset().y >= sv.getMaxScrollOffset().y - 5};
})()"""


def find_hero(b, name):
    """HERO_PICK_JS for name on the open picker, dragging its list down a page at a time while name is not listed,
    till the list's end: with 30 heroes the low-power ones (夜莺, 石太郎) sit below the rows it builds."""
    import tools
    for page in range(10):      # a cap only: the list's end stops it first
        r = b.p.call("Runtime.evaluate", expression=f"{HERO_PICK_JS}({json.dumps([name])})",
                     returnByValue=True)["result"].get("value")
        v = b.p.call("Runtime.evaluate", expression=HERO_VIEW_JS, returnByValue=True)["result"].get("value")
        if not r or "name" in r or not v or v["end"] or page == 9:
            return r
        h = v["bottom"] - v["top"]
        tools.drag(b, (v["x"], v["top"] + int(h * 0.8)), (v["x"], v["top"] + int(h * 0.2)))
        time.sleep(1.0)


def pick_heroes(b, names):
    """Put names into the open NBattleMain's hero slots, the first one listed in slot 1, the next in slot 2; a slot
    with none of them listed keeps its hero. Picking a hero that sits in the other slot swaps the two."""
    slot, got = 0, []
    for name in names:
        heads = [i for i in buttons(b, "win") if i["name"] == "TroopsHeadItem" and "Herobgnode" in i["path"]]
        if slot >= len(heads):
            break
        b.click(heads[slot]["x"], heads[slot]["y"], wait=1.5)
        r = find_hero(b, name)
        if not r or "name" not in r:
            close_popups_until(b, "NBattleMain")
            continue
        if r["cur"]:
            close_popups_until(b, "NBattleMain")
        else:
            # the list reuses its cells while it scrolls: the cell found before the scroll may show another hero
            # now. Tap only once two reads 0.4 s apart put name at the same spot
            last = None
            for _ in range(8):
                time.sleep(0.4)
                r = b.p.call("Runtime.evaluate", expression=f"{HERO_PICK_JS}({json.dumps([name])})",
                             returnByValue=True)["result"].get("value")
                spot = r and "name" in r and (r["x"], r["y"])
                if spot and spot == last:
                    break
                last = spot
            if not r or "name" not in r:
                close_popups_until(b, "NBattleMain")
                continue
            b.click(r["x"], r["y"], wait=1.5)
            b.click(heads[slot]["x"], heads[slot]["y"], wait=1.5)    # check the slot took name
            r = find_hero(b, name)
            close_popups_until(b, "NBattleMain")
            if not r or not r.get("cur"):
                log(f"march: picked {name} for slot {slot + 1}, the slot holds another hero")
                continue
        got.append(name)
        slot += 1
    return got


GATHER_LOCK = GATHER_HEROES + FOOD_HEROES     # only gather sends these: every other march swaps them out (guard_heroes)


SLOT_HEROES_JS = r"""(() => {
  // the open NBattleMain's hero slots in order: each slot's hero name from its TroopsHeadItem's hero data, '' for an
  // empty slot; null when a slot cannot be read (then the slots are set by hand as before)
  const root = cc.find('UICanvas/PopLayer/NBattleMain'), C = cc.js._registeredClassNames['TroopsHeadItem'];
  if (!root || !C) return null;
  const L = __require('LocalManager').LOCAL, up = n => { for (; n; n = n.parent) if (n.name === 'Herobgnode') return true; return false; };
  const items = root.getComponentsInChildren(C).filter(c => c.node.activeInHierarchy && up(c.node));
  if (!items.length) return null;
  const names = items.map(c => {
    for (const k of Object.keys(c)) { const v = c[k]; if (v && typeof v === 'object' && typeof v._name === 'string' && v._id !== undefined) return L.getText(v._name); }
    return null;
  });
  return names.some(n => n === null) ? null : names;
})()"""


def heroes_ready(b, names=()):
    """The open NBattleMain's hero slots already hold names, the first in slot 1 and so on, and no gathering hero
    (GATHER_LOCK): the panel keeps the last march's heroes, so the pickers need not be opened (the player). False when
    the slots cannot be read."""
    now = b.p.call("Runtime.evaluate", expression=SLOT_HEROES_JS, returnByValue=True)["result"].get("value")
    return bool(now) and list(now[:len(names)]) == list(names) and not set(now) & set(GATHER_LOCK)


def set_heroes(b, names=()):
    """names into the hero slots and no gathering hero in any, unless they stand so already (heroes_ready)."""
    if heroes_ready(b, names):
        return
    if names:
        pick_heroes(b, names)
    guard_heroes(b)


def guard_heroes(b):
    """On the open NBattleMain, put the strongest listed hero outside GATHER_LOCK into any slot holding a gathering
    hero: the panel keeps the heroes of the last march, so a hunt, rally, truck or radar march would take them."""
    heads = [i for i in buttons(b, "win") if i["name"] == "TroopsHeadItem" and "Herobgnode" in i["path"]]
    placed = set()          # heroes of the slots checked so far: picking one swaps the gathering hero into its slot
    for h in heads:
        b.click(h["x"], h["y"], wait=1.5)
        r = b.p.call("Runtime.evaluate", expression=f"{HERO_PICK_JS}([])", returnByValue=True)["result"].get("value")
        if not r or r["now"] not in GATHER_LOCK:
            if r:
                placed.add(r["now"])
            close_popups_until(b, "NBattleMain")
            continue
        other = next((n for n in r["listed"] if n and n not in GATHER_LOCK and n not in placed and n != r["now"]), None)
        pos = other and b.p.call("Runtime.evaluate", expression=f"{HERO_PICK_JS}({json.dumps([other])})",
                                 returnByValue=True)["result"].get("value")
        if pos and "name" in pos and not pos["cur"]:
            b.click(pos["x"], pos["y"], wait=1.5)
            placed.add(other)
            log(f"march: {r['now']} kept for gathering, {other} goes instead")
        else:
            close_popups_until(b, "NBattleMain")


def send_march(b, wait=2.0, guard=True, quick=True):
    """一键上阵 (quick: the caller has not filled the lineup), then 出征 on the open NBattleMain. True when the march
    left: the panel closed and the game did not offer AddMarchUINode. guard: no gathering hero goes (guard_heroes);
    only gather's own marches pass False."""
    quick = quick and find(b, "win", text="一键上阵")
    if quick:
        press(b, quick, wait=1.0)
    if guard:
        guard_heroes(b)
    march = find(b, "win", text="出征")
    went = bool(march) and safe(march) and "NBattleMain" not in press(b, march, wait=wait)
    return not march_refused(b) and went


def rally_march(b, own=False):
    """出征 a rally from the open NBattleMain with one unit, the strongest in reserve: a rally pays its 队员奖励 per
    member whatever it brings, and a full lineup would take the places other members need. No gathering hero goes.
    A rally of our own (own) takes 琪琪 first: her 透视眼镜 takes 2 体力 off a 战锤 as off a 黑暗军团."""
    set_heroes(b, HUNT_HEROES if own else ())
    st = battle_state(b)
    seen = [u for u in st.get("reserve", []) if u["seen"]]
    mine = st.get("mine") or []
    # the last march's lineup is kept: one unit at least as strong as any in reserve is the lineup already
    if len(mine) == 1 and mine[0]["p"] >= max((u["p"] for u in seen), default=0):
        seen = mine
    else:
        clear_lineup(b)
        seen = [u for u in battle_state(b).get("reserve", []) if u["seen"]]
        if seen:
            u = max(seen, key=lambda u: u["p"])
            b.click(u["x"], u["y"], wait=0.6)
    march = find(b, "win", text="出征") or find(b, "win", name="button", text="战斗")     # our own 战锤 rally showed 战斗
    went = bool(seen) and bool(march) and safe(march) and "NBattleMain" not in press(b, march, wait=2.0)
    if march_refused(b):
        close_popups_until(b, "NBattleMain")
        went = False
    if not went:
        clear_lineup(b)
        close_popups(b)
    return went


def open_search(b, toggle, text):
    """The world map's 搜索 panel (btn_Fight) on its tab toggle/text. True when the tab is shown."""
    f = find(b, "hud", name="btn_Fight")
    if not f or "prefabMonsterSearchNew" not in press(b, f, wait=1.5):
        return False
    tab = find(b, "win", name=toggle, text=text)
    if not tab:
        close_popups(b)
        return False
    b.click(tab["x"], tab["y"], wait=1.0)
    return True


_radar_waiting = False      # a radar 攻击 task found every queue out: gather leaves the next free queue to it
_radar_store = None         # (雷达储存任务数, its cap) at the last radar read
RADAR_STORE_FULL = 3        # 储存任务数 this close to its cap counts as full: 主力 comes home for the radar
# a card of the 资源田 tab, not a button in the scene: 金矿 (667, 534), 油田 (804, 534), 农田 (941, 534)
OIL_FIELD = (804, 534, "石油")
FOOD_FIELD = (941, 534, "粮食")
# the gathering teams, in order: (name, 资源田 card x, y, kind, heroes). 大郎 always; the 粮食 team only with 3 march
# queues or more. Together they leave one queue free for 主力's hunts (CAPPED_TEAMS). A team's heroes not home: it
# does not go (no one else in their place). The 粮食 team takes the weakest troops home (weak_lineup), so 主力's stay
# for hunting. A 金矿 field pays about what the base's 金矿 make in a few minutes an hour (the player), so no team
# gathers gold
GATHER_TEAMS = (("dalang", *OIL_FIELD, GATHER_HEROES), ("food", *FOOD_FIELD, FOOD_HEROES))
STOCK_JS = """(() => { const r = __require('DataCenter').DATA.UserData._resourceData; return [r._oila, r._soil]; })()"""   # 石油, 粮食


def library_team(b):
    """The team that takes an open 资料库 (the player): the one whose own field pays the resource there is more of,
    so the scarcer one keeps being gathered. 粮食 (凯特库里's team, with its 采集 bonus) under 石油: 大郎 goes there,
    else the 粮食 team."""
    v = b.p.call("Runtime.evaluate", expression=STOCK_JS, returnByValue=True)["result"].get("value")
    return "dalang" if v and v[1] < v[0] else "food"
CAPPED_TEAMS = ("dalang", "food")
FOOD_QUEUES = 3             # the 粮食 team goes only with this many march queues or more
GATHER_RETRY = 600          # a team's heroes not home or no field found: it tries again after this long
_gather_until = {}          # team name: when it tries again
GATHER_FILE = os.path.join(D, "gather.json")    # {team name: marchId of its march}: kept over restarts


ENERGY_JS = """(() => {
  // 体力 now and its cap, from the game data (any scene)
  try { let D = null; for (const n of ['GameData', 'DataCenter', 'DATA']) { try { const x = __require(n); if (x.DATA) { D = x.DATA; break; } } catch (e) {} }
        const e = D.UserData._energys.find(x => x._type === 1);
        return [e.Point, e.PointMax]; } catch (e) { return null; }
})()"""
MARCH_CELLS_JS = """(() => {
  // the world map's march list: [x, y, marchId, gathering, hero] of each march out. gathering: its type icon is a
  // resource one (img_march_common_<resource type>, _tower_ for a 超级矿, _alliance_ for a 资料库); hero: the name of
  // the hero whose icon the cell shows, '' when unknown
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), L = __require('LocalManager').LOCAL;
  const heroes = {};
  HeroController.getInstance().getHaveHeroList().forEach(h => { heroes[h._icon.split('/').pop()] = L.getText(h._name); });
  return cc.find('UICanvas').getComponentsInChildren('NWorldMapUIMyMarchCellComponent')
    .filter(c => c.node.activeInHierarchy && c._marchId).map(c => {
      const n = c.node, cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
      const w = n.convertToWorldSpaceAR(cc.v2(0, 0)), k = cam.zoomRatio * r.height / d.height;
      const icon = n.getComponentsInChildren(cc.Sprite).map(s => s.spriteFrame && s.spriteFrame.name).find(x => /^hero_icon/.test(x || ''));
      return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k) + 19, Math.round(r.top + r.height / 2 - (w.y - cw.y) * k) + 19,
              String(c._marchId), /img_march_(common|tower|alliance)_\\d+$/.test(c._marchTypeIcon), heroes[icon] || ''];
    });
})()"""


def energy(b):
    """(体力, cap) or None."""
    v = b.p.call("Runtime.evaluate", expression=ENERGY_JS, returnByValue=True)["result"].get("value")
    return tuple(v) if v else None


def march_cells(b):
    """[(x, y, marchId, gathering, hero)] of the marches out; the world map only."""
    return [tuple(c) for c in b.p.call("Runtime.evaluate", expression=MARCH_CELLS_JS, returnByValue=True)["result"].get("value") or []]


def team_ids():
    """{team name: marchId} of the GATHER_TEAMS marches gather sent, kept in GATHER_FILE so a restart knows them."""
    try:
        v = json.load(open(GATHER_FILE))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def set_team_id(name, mid):
    json.dump({**team_ids(), name: mid}, open(GATHER_FILE, "w"))


def tap_middle(b):
    """Tap the middle of the game canvas, where the camera has just centred a tile."""
    r = b.p.call("Runtime.evaluate", expression="cc.game.canvas.getBoundingClientRect().toJSON()",
                 returnByValue=True)["result"]["value"]
    b.click(round(r["left"] + r["width"] / 2), round(r["top"] + r["height"] / 2), wait=1.5)


RECALL_ENERGY = 0.8


def recall_reason(b):
    """Why gathering marches other than 大郎's and the 粮食 team's come home now, or None: 体力 at RECALL_ENERGY of its
    cap (the player: not called back too often), the radar's 储存任务数 nearly full, or the 联盟机甲 hours (the reset to the droid's end, every day)."""
    e = energy(b)
    if e is not None and e[0] >= e[1] * RECALL_ENERGY:
        return f"体力 {e[0]}/{e[1]}"
    if _radar_store is not None and _radar_store[0] >= _radar_store[1] - RADAR_STORE_FULL:
        return f"雷达储存任务数 {_radar_store[0]}/{_radar_store[1]}"
    if droid_time(b):
        return "联盟机甲 time"
    return None


def recall_march(b, x, y):
    """撤回 (free) the gathering march at (x, y) of the world map's march list; its load comes home with it. True when
    pressed. Ends on the world map."""
    global _march_full_until
    b.click(x, y, wait=1.5)             # the camera centres on the march
    tap_middle(b)
    back = find(b, "win", name="btnFix", text="撤回")
    ok = bool(back and "采集量" in tips(b))
    if ok:
        press(b, back, wait=1.5)
        _march_full_until = 0.0
    close_popups(b)
    to_world(b)
    return ok


def temp_marches(cells, ids):
    """The temp gathering marches among cells (march_cells), the ones recall_main, library_first and launch_tower may
    call back: neither CAPPED_TEAMS' by the marchId in ids (team_ids) nor with a GATHER_LOCK hero (a team's own march
    whose id is stale, a team sent by hand). None when there are some but 大郎's march is not known: any may be his."""
    temp = [c for c in cells if c[3] and c[2] not in {ids.get(t) for t in CAPPED_TEAMS} and c[4] not in GATHER_LOCK]
    return None if temp and not ids.get("dalang") else temp


def library_first(b):
    """An alliance 资料库 open with none of ours on it comes before all other gathering (the player): the team
    library_team picks goes there once home (out gathering it is left alone: the player), and with the team home and
    no queue free a temp gathering march (not the teams') is recalled. The 资料库 (library_open) or None."""
    lib = library_open(b)
    if not lib:
        return None
    to_world(b)
    out = march_out(b)
    team = library_team(b)
    if not out or team == "food" and out[1] < FOOD_QUEUES:
        return lib
    cells, ids = march_cells(b), team_ids()
    heroes = FOOD_HEROES if team == "food" else GATHER_HEROES
    mine = next((c for c in cells if c[2] == ids.get(team) or c[4] in heroes), None)
    if mine:        # out: the 资料库 waits for it to come home
        return lib
    temp = out[0] >= out[1] and next(iter(temp_marches(cells, ids) or ()), None)
    if temp and recall_march(b, temp[0], temp[1]):
        log(f"gather: {temp[4] or 'a march'} recalled to free a queue for {lib[3]}")
    return lib


def recall_main(b):
    """Gathering marches other than CAPPED_TEAMS' (team_ids: the player's own) come home for
    recall_reason. Their gathered load comes home with them. Field popup → 撤回 (free)."""
    why = recall_reason(b)
    if not why:
        return
    to_world(b)
    mains = temp_marches(march_cells(b), team_ids())
    if mains is None:
        return log("gather: 大郎's march not known, 主力 not recalled")
    recalled = False
    for x, y, *_ in mains:
        if recall_march(b, x, y):
            log(f"gather: recalled 主力 ({why})")
            recalled = True
    close_popups(b)
    if recalled:    # the queues it freed go to 自动加入: 战锤 and 难民营 are ticked and it is on, read now (the player)
        global _rally_last, _rally_read
        _rally_last = _rally_read = 0.0
        auto_rally(b)


LIBRARY_JS = """(() => {
  // an alliance 资料库 (超级矿, territory type 2: 通用科技资料库, 核心建筑资料库) that can be gathered (State 3), and
  // whether a march of ours is on one (marchType 61): [x, y, ours, name] or null
  const U = __require('DataCenter').DATA.UserData, td = U.Alliance && U.Alliance.territoryData;
  if (!td) return null;
  const m = (td.getTerritoryItemIdArrByType(2) || []).map(i => td.getTerritoryItemDataById(i)).find(d => d && d.State === 3);
  if (!m) return null;
  const p = m.WorldMapPos || m.point, MM = __require('NWorldMapMarchModel').default.instance,
        DD = __require('NWorldMapData').default.instance;
  const ours = Object.keys(MM.myMarch || {}).some(id => { const x = DD.marches[id]; return x && x.marchType === 61; });
  return [p.x, p.y, ours, m.Name];
})()"""
LIBRARY_SPOT_JS = """((tx, ty) => {
  // where the 资料库 at tile (tx, ty) is on screen: its world-map entity (type 40) if loaded, else reckoned from our
  // city's entity (112 map units a tile along x; y -60.75 a tile along y and -10 along x): [x, y, loaded]
  const W = __require('NWorldMapData').default.instance, U = __require('DataCenter').DATA.UserData;
  const cam = cc.Camera.cameras.find(c => c.node.name === 'Main Camera');
  if (!cam) return null;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), k = cam.zoomRatio * r.height / d.height;
  let me = null, t = null;
  W.entities.forEach(e => { if (e.type === 40 && Math.abs(e.tileX - tx) <= 2 && Math.abs(e.tileY - ty) <= 2) t = e;
                            if (e.type === 1 && e.extData && e.extData.pid === U.UID) me = e; });
  if (!t && !me) return null;
  const sx = t ? t.screenX : me.screenX + 112 * (tx - me.tileX), sy = t ? t.screenY : me.screenY - 60.75 * (ty - me.tileY) - 10 * (tx - me.tileX);
  return [Math.round(r.left + r.width / 2 + (sx - cam.node.x) * k), Math.round(r.top + r.height / 2 - (sy - cam.node.y) * k), !!t];
})"""


def library_open(b):
    """The alliance's gatherable 资料库 ([x, y, ours, name]) when no march of ours is on one (it pays more than a field:
    the player), else None."""
    try:
        v = b.p.call("Runtime.evaluate", expression=LIBRARY_JS, returnByValue=True)["result"].get("value")
    except Exception:
        return None
    return v if v and not v[2] else None


def gather_library(b, names, lib):
    """The team in names to the 资料库 lib (library_open): on the world map the camera is dragged until its tile is
    on screen (LIBRARY_SPOT_JS), the tile tapped → 采集 → + (btnAdd) → march_team. True when it went, False when the
    team did not go from it, None when it was not reached: gather sends the team to a 粮食 field then."""
    import tools
    x, y, _, name = lib
    close_popups(b)
    to_world(b)
    for _ in range(8):
        v = b.p.call("Runtime.evaluate", expression=f"{LIBRARY_SPOT_JS}({x}, {y})", returnByValue=True)["result"].get("value")
        if not v:
            break
        sx, sy, seen = v
        if seen and 200 < sx < 1400 and 200 < sy < 700:
            b.click(sx, sy, wait=1.5)
            g = find(b, "win", name="btnGather", text="采集")
            if "NWorldAllianceMinePopup" not in wins(b) or "资料库" not in tips(b) or not g:
                break
            press(b, g, wait=2.0)
            add = find(b, "win", name="btnAdd")
            if not add or "NBattleMain" not in press(b, add, wait=2.5):
                break
            return march_team(b, names, name)
        dx, dy = max(-500, min(500, 800 - sx)), max(-250, min(250, 450 - sy))
        tools.drag(b, (800, 450), (800 + dx, 450 + dy))
        time.sleep(1.0)
    log(f"gather: {name} not reached")
    close_popups(b)
    return None


TOWER_JS = """(() => {
  // 发射井占领 (Tuesdays 22:00, 2 hours): [start, end, now, the silos our alliance holds as [id, x, y]]
  const D = __require('DataCenter').DATA, U = D.UserData, d = U.LaunchTowerData, T = __require('TableManager').TABLE;
  const aid = U.Alliance && U.Alliance.Aid;
  if (!d || !d.start || !aid) return null;
  const ours = d.list.filter(x => x.owner === aid).map(x => {
    const r = T.getTableDataById('throne_v2', String(x.id)) || {};
    return [x.id, r.pos_x, r.pos_y];
  });
  return [d.start, d.end, D.ServerTime, ours];
})()"""
ENTITY_SPOT_JS = """((type, tx, ty) => {
  // screen point of the loaded world-map entity of a type at tile (tx, ty) (the 发射井 is type 10), or null
  const W = __require('NWorldMapData').default.instance, cam = cc.Camera.cameras.find(c => c.node.name === 'Main Camera');
  if (!cam) return null;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), k = cam.zoomRatio * r.height / d.height;
  let t = null;
  W.entities.forEach(e => { if (e.type === type && e.tileX === tx && e.tileY === ty) t = e; });
  return t ? [Math.round(r.left + r.width / 2 + (t.screenX - cam.node.x) * k), Math.round(r.top + r.height / 2 - (t.screenY - cam.node.y) * k)] : null;
})"""
GOTO_TILE_JS = """((x, y) => {
  // the world map's camera to tile (x, y) of our server (the game's own jump, as a coordinate link does)
  const W = __require('WorldMapTools'), U = __require('DataCenter').DATA.UserData;
  (W.default || W).goToWorldMapByPos({x: x, y: y, s: U.ServerId});
  return true;
})"""


def goto_tile(b, x, y):
    """The world map centred on tile (x, y). True when the game took the jump."""
    to_world(b)
    ok = run_js(b, f"{GOTO_TILE_JS}({x}, {y})")
    time.sleep(2.5)
    return bool(ok)


TOWER_HEROES = ("琪琪",)        # 主力 (the player): the lineup's preset 琪琪 and her partner go
TOWER_RECALL_WAIT = 180        # seconds a recalled temp march gets to come home; the tower step runs this much longer
_tower_done = 0         # the start of the 发射井占领 the 主力 was sent to
_tower_day = ""         # the day the 发射井占领 was last announced in the log


def launch_tower(b):
    """发射井占领 (the player): once a week, as it opens, the 主力 goes into a 发射井 our alliance holds (增援), and
    stays there scoring by the minute. A temp gathering march (not 大郎's or the 粮食 team's) is recalled first when no
    queue is free. Nothing is attacked: with no 发射井 ours yet, it waits for the next round. The camera reaches the
    发射井 by the game's coordinate jump (goto_tile)."""
    global _tower_done, _tower_day
    import tools
    v = run_js(b, TOWER_JS)
    if not v:
        return
    start, end, now, ours = v
    day = datetime.datetime.fromtimestamp(start).strftime("%m-%d")
    if day == datetime.datetime.fromtimestamp(now).strftime("%m-%d") and _tower_day != day:
        _tower_day = day
        log(f"tower: 发射井占领 today {datetime.datetime.fromtimestamp(start):%H:%M}-{datetime.datetime.fromtimestamp(end):%H:%M}")
    if not start <= now < end - 600 or _tower_done == start:
        return
    if not ours:
        return log("tower: no 发射井 ours yet")
    home = run_js(b, "(() => { const L = __require('LocalManager').LOCAL; return HeroController.getInstance()"
                     ".getHaveHeroList().filter(h => !h._state).map(h => L.getText(h._name)); })()") or []
    if not all(h in home for h in TOWER_HEROES):
        return log("tower: 琪琪 not home")
    close_popups(b)
    to_world(b)
    out = march_out(b)
    if out and out[0] >= out[1]:
        temp = next(iter(temp_marches(march_cells(b), team_ids()) or ()), None)
        if not temp or not recall_march(b, temp[0], temp[1]):
            return log("tower: no queue free and no temp gathering march to recall")
        log(f"tower: {temp[4]} recalled for the 主力")
        for _ in range(TOWER_RECALL_WAIT // 3):     # the recalled march has to come home before its queue is free
            time.sleep(3)
            m = run_js(b, MARCH_DATA_JS)
            if m and m[0] < m[1]:
                break
        else:
            return log("tower: the recalled march is not home yet")
    tid, tx, ty = ours[0]
    if not goto_tile(b, tx, ty):
        return log(f"tower: could not reach 发射井 {tid} ({tx},{ty})")
    spot = None
    for _ in range(10):
        spot = run_js(b, f"{ENTITY_SPOT_JS}(10, {tx}, {ty})")
        if spot and 200 < spot[0] < 1400 and 200 < spot[1] < 700:
            break
        if spot:
            tools.drag(b, (800, 450), (800 + max(-500, min(500, 800 - spot[0])), 450 + max(-250, min(250, 450 - spot[1]))))
        time.sleep(1.0)
    if not spot:
        return log(f"tower: 发射井 {tid} not on the map")
    b.click(spot[0], spot[1], wait=2.0)
    r = find(b, "win", name="btnReinforce")
    if "FightLaunchTowerPopup" not in wins(b) or not r:
        close_popups(b)
        return log("tower: no 增援 on the 发射井")
    if "NBattleMain" not in press(b, r, wait=2.5):
        close_popups(b)
        return log("tower: 增援 did not open the lineup")
    # the panel keeps the last march's heroes and 一键上阵 fills only the troops: 琪琪 goes into slot 1 first, as
    # hunt5_one does, since the heroes set how many units the march takes
    if not heroes_ready(b, TOWER_HEROES):
        if len(pick_heroes(b, TOWER_HEROES)) < len(TOWER_HEROES):
            clear_lineup(b)
            close_popups(b)
            return log(f"tower: {'/'.join(TOWER_HEROES)} could not be put into the lineup")
        guard_heroes(b)
    quick = find(b, "win", text="一键上阵")
    if quick:
        press(b, quick, wait=1.0)
    go = next((x for x in buttons(b, "win") if x["name"] == "button" and x["text"].startswith("战斗")), None)
    before = (run_js(b, MARCH_DATA_JS) or [0])[0]
    if go:
        press(b, go, wait=3.0)
    after = (run_js(b, MARCH_DATA_JS) or [0])[0]
    close_popups(b)
    if after > before:
        _tower_done = start
        log(f"tower: 主力 sent into 发射井 {tid} ({tx},{ty})")
    else:
        log(f"tower: the 主力 did not leave for 发射井 {tid}")


COS_JS = """(() => {
  // 圣诞魔法变装秀 (activity type 113): [used today, daily cap (type_para2), magic ready at (lastCosEndTime)] or null
  const AC = __require('ActivityController').ActivityController.Instance;
  if (!AC.ActivityCastleCosOpen) return null;
  const m = AC.getActivityMap(), vals = m instanceof Map ? [...m.values()] : Object.values(m);
  const a = vals.find(x => x && x.type === 113 && x.extra);
  return a ? [Number(a.extra.todayCosNum) || 0, Number(a.type_para2) || 5, Number(a.extra.lastCosEndTime) || 0,
              __require('DataCenter').DATA.ServerTime] : null;
})()"""
COS_TARGETS_JS = """(() => {
  // alliance members' cities on the world map not wearing a 变装 skin, nearest the screen centre first: [x, y, name]
  const D = __require('DataCenter').DATA, U = D.UserData, W = __require('NWorldMapData').default.instance;
  const cos = (__require('ActivityController').ActivityController.Instance.getCastleCosInfo() || []).map(x => x.id);
  const cam = cc.Camera.cameras.find(c => c.node.name === 'Main Camera');
  if (!cam || !U.Alliance || !U.Alliance.Aid) return [];
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), k = cam.zoomRatio * r.height / d.height;
  const cx = r.left + r.width / 2, cy = r.top + r.height / 2, out = [];
  W.entities.forEach(e => {
    const x = e.extData || {};
    if (e.type !== 1 || x.pid === U.UID || x.aid !== U.Alliance.Aid || cos.indexOf(x.skinId) >= 0) return;
    const px = Math.round(cx + (e.screenX - cam.node.x) * k), py = Math.round(cy - (e.screenY - cam.node.y) * k);
    if (px < r.left + 150 || px > r.right - 150 || py < r.top + 150 || py > r.bottom - 150) return;
    let name = ''; try { name = JSON.parse(x.playerInfo).username; } catch (er) {}
    out.push([px, py, name]);
  });
  return out.sort((a, b) => Math.hypot(a[0] - cx, a[1] - cy) - Math.hypot(b[0] - cx, b[1] - cy)).slice(0, 5);
})()"""


_cos_until = 0.0         # the magic's next cast as the server said it (the activity's lastCosEndTime lags behind)


def castle_cos(b):
    """圣诞魔法变装秀: 5 casts a day, 5 minutes apart (activity_des_920018), each on another commander's city pays a
    圣诞礼盒. When the magic is ready, an alliance member's city near ours on the world map (COS_TARGETS_JS) → its
    popup's 魔法变装 (BtnCastlecos). A 恢复中 tip gives the time left; the count going up or the popup giving way to
    another window says it worked."""
    global _cos_until
    v = b.p.call("Runtime.evaluate", expression=COS_JS, returnByValue=True)["result"].get("value")
    if not v or v[0] >= v[1] or v[2] > v[3] or time.time() < _cos_until:
        return
    tried = set()
    for _ in range(5):      # a city that did not take it is shut with close_popups, which goes home: each try maps afresh
        to_world(b)
        targets = b.p.call("Runtime.evaluate", expression=COS_TARGETS_JS, returnByValue=True)["result"].get("value") or []
        t = next((t for t in targets if (t[2] or (t[0], t[1])) not in tried), None)
        if not t:
            break
        x, y, name = t
        tried.add(name or (x, y))
        b.click(x, y, wait=1.5)
        i = find(b, "win", name="BtnCastlecos")
        if not i or "NWorldCityPopup" not in wins(b):
            close_popups(b)
            continue
        after = press(b, i, wait=1.0)
        wait = re.search(r"恢复中.*?(\d+):(\d\d):(\d\d)", tips(b).replace(" ", ""))
        now = b.p.call("Runtime.evaluate", expression=COS_JS, returnByValue=True)["result"].get("value")
        close_popups(b)
        if wait:
            h, m, sec = map(int, wait.groups())
            _cos_until = time.time() + h * 3600 + m * 60 + sec + 5
            return log(f"castle cos: magic recovering, {m}:{sec:02d} left")
        if (now and now[0] > v[0]) or after != ["NWorldCityPopup"]:
            _cos_until = time.time() + 300
            return log(f"castle cos: {name} dressed up ({now and now[0]}/{v[1]}, windows {after})")
    log("castle cos: no city took the magic")


def gather(b):
    """采集 on the world map by the GATHER_TEAMS: 大郎 (GATHER_HEROES) to a 石油 field, and with 3 march queues or more
    a 粮食 team (FOOD_HEROES) to a 粮食 field. While an alliance 资料库 is open with none of ours on it (library_open),
    the team library_team picks goes there instead: the other keeps the scarcer resource coming.
    大郎's and the 粮食 team's marches (CAPPED_TEAMS) take at most all queues but one: that one stays for 主力's hunts.
    A team whose march is not out goes again as soon as a queue is free: the troops that came home are merged first
    (merge_home_troops), then gather_one or gather_library. Runs before hammer every round,
    so hunting never takes their queues. Any other gathering march (the player's own) recall_main
    calls back. 设置's 自动采集 turns this off."""
    recall_main(b)
    if not b.on("gather"):
        return
    lib = library_first(b)
    if _radar_waiting and not lib:      # radar 攻击 gives commander exp (3 stars), gathering only resources
        return log("gather: a radar task waits for a march queue, not sending")
    teams = [t for t in GATHER_TEAMS if time.time() >= _gather_until.get(t[0], 0)
             and (not _radar_waiting or lib and t[0] == library_team(b))]     # an open 资料库 goes before the radar too
    if not teams:
        return
    close_popups(b)         # a window over the world map hides the 行军 label: march_out reads None
    to_world(b)
    for name, x, y, kind, heroes in teams:
        out = march_out(b, data=False)      # the label, not the data: with it hidden march_cells reads [] (as hunt5)
        if out is None:
            log("gather: 行军 label not on screen, not sending")
            break
        if name != "dalang" and out[1] < FOOD_QUEUES:
            continue
        cells = march_cells(b)
        ids = team_ids()
        mine = [c[2] for c in cells if c[4] in heroes]
        if mine and ids.get(name) not in {c[2] for c in cells}:     # sent by hand or its id missed: known from now on
            set_team_id(name, mine[0])
            ids = team_ids()
        gathering = sum(1 for c in cells if c[3] and c[2] in {ids.get(t) for t in CAPPED_TEAMS})
        if ids.get(name) in {c[2] for c in cells} or out[0] >= out[1]:
            continue
        lib = library_open(b) if name == library_team(b) else None
        if name in CAPPED_TEAMS and gathering >= out[1] - 1 and not lib:
            continue
        merge_home_troops(b)
        before = {c[2] for c in march_cells(b)}
        went = gather_library(b, heroes, lib) if lib else None
        if went is None:        # no 资料库 open, or not reached: the field
            to_world(b)
            went = gather_one(b, x, y, kind, heroes)
        if went:
            time.sleep(1.0)
            new = [c[2] for c in march_cells(b) if c[2] not in before]
            set_team_id(name, new[0] if new else "")
        else:
            _gather_until[name] = time.time() + GATHER_RETRY
        to_world(b)
    close_popups(b)


_march_used = None      # 行军 used at the last read
_troops_home = True     # a march came home since troops were last merged (also on start: some may have come back)


def march_out(b, data=True):
    """(used, total) march queues from the world map's 行军 label, else (data) from the player's data; None when
    neither (data=False: off the world map, as the label tells). Fewer out than at the last read
    means a march came home: its troops wait for merge_home_troops."""
    global _march_used, _troops_home
    v = b.p.call("Runtime.evaluate", expression=MARCH_JS, returnByValue=True)["result"].get("value")
    m = re.match(r"\s*(\d+)\s*/\s*(\d+)", v or "")
    if m:
        used, total = int(m.group(1)), int(m.group(2))
    else:       # the label is often not up (a window, a map load): the player's data has the same counts
        d = data and run_js(b, MARCH_DATA_JS)
        if not d:
            return None
        used, total = d
    if _march_used is not None and used < _march_used:
        _troops_home = True
    _march_used = used
    return used, total


def merge_home_troops(b):
    """Before gather sends a march: when one came home, merge the troops first (车库/船坞/机场 and on the
    ground), so they go out a level up. Ends on the world map. True when it merged."""
    global _troops_home
    out = march_out(b)
    if not _troops_home or out is None or out[0] >= out[1]:
        return False
    _troops_home = False
    import tools
    close_popups(b)         # 主城: merging is on the home island
    _store_last.clear()     # store_merge skips a store merged a moment ago
    tools.merge_troops(b, tuple(tools.FACTORY))
    log("march: troops came home, merged before sending")
    close_popups(b)
    to_world(b)
    return True


def gather_one(b, x, y, kind, names):
    """One gathering march to the nearest field of kind, from the world map, led by the heroes in names; the lineup
    is march_team's. True when it went."""
    if not open_search(b, "toggle2", "资源田"):
        log("gather: search panel did not open")
        return False
    b.click(x, y, wait=0.8)
    go = find(b, "win", name="btnFix", text="搜索")
    if not go or "NWorldResourcePopup" not in press(b, go, wait=3.0):
        log(f"gather: no {kind} found")
        close_popups(b)
        return False
    take = find(b, "win", name="btnFix", text="采集")
    if take:
        press(b, take, wait=2.5)
    if march_refused(b):
        close_popups(b)
        return False
    if not take or "NBattleMain" not in wins(b):
        log(f"gather: {kind} march panel did not open ({tips(b)[:60]})")
        close_popups(b)
        return False
    return march_team(b, names, kind)


def march_team(b, names, kind):
    """From the open NBattleMain of a gathering march: the heroes in names, then 大郎's troops by type_lineup (海军) or
    一键上阵, any other team's the weakest (weak_lineup), and 出征. True when it went."""
    heroes = pick_heroes(b, names)
    if len(heroes) < len(names):    # one is out (or on a dig): the slot left would keep the last march's hero
        log(f"gather: {'/'.join(n for n in names if n not in heroes)} not home, not sent")
        close_popups(b)
        return False
    if names == GATHER_HEROES:
        went = send_march(b, guard=False, quick=not type_lineup(b, NAVY))
    else:
        weak_lineup(b)
        march = find(b, "win", text="出征")
        went = bool(march) and safe(march) and "NBattleMain" not in press(b, march, wait=2.0)
        if march_refused(b):
            close_popups_until(b, "NBattleMain")    # the offer first: clear_lineup taps the lineup cells
            went = False
        if not went:
            clear_lineup(b)
            close_popups(b)
    log(f"gather: {kind} {'sent' if went else 'not sent'} with {heroes}")
    return went


HAMMER_EVERY = 600          # a rally of our own takes about 5 minutes to gather and fight
_hammer_last = 0.0
HUD_JS = """(() => {
  // 体力 (world map top bar)
  const ls = cc.find('UICanvas').getComponentsInChildren(cc.Label).filter(l => l.node.activeInHierarchy);
  const e = ls.find(l => l.node.parent.name === 'ProgressEnergy');
  return e ? e.string : null;
})()"""
LEVEL_JS = """(() => {
  const l = cc.find('UICanvas').getComponentsInChildren(cc.Label).find(l => l.node.activeInHierarchy && l.node.name === 'levelLabel');
  return l ? l.string : null;
})()"""


BATTLE_JS = r"""(() => {
  // NBattleMain: our placed units (Attackers, a tap on the cell takes one off), the enemy's (Defenders), the units in
  // reserve (battleArmyItem, a tap puts one into the next free cell), 已上阵 x/y and the game's verdict (powerTips)
  const root = cc.find('UICanvas/PopLayer/NBattleMain');
  if (!root) return null;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const at = n => {
    const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = n.convertToWorldSpaceAR(cc.v2(0, 0));
    const k = cam.zoomRatio * r.height / d.height;
    return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)];
  };
  const up = (n, name) => { for (; n; n = n.parent) if (n.name === name) return n; return null; };
  const ls = root.getComponentsInChildren(cc.Label).filter(l => l.node.activeInHierarchy);
  const units = side => ls.filter(l => l.node.parent.name === 'Blood' && up(l.node, side))
    .map(l => { const [x, y] = at(up(l.node, 'PrefabPlaceHolder')); return {p: l.string, x, y}; });
  const one = name => (ls.find(l => l.node.name === name) || {}).string || '';
  const view = root.getComponentsInChildren(cc.ScrollView).find(v => up(v.node, 'Bottom'));
  const box = view && view.node.getChildByName('view').getBoundingBoxToWorld();
  const reserve = ls.filter(l => l.node.parent.name === 'ProgressExp' && up(l.node, 'battleArmyItem')).map(l => {
    const n = up(l.node, 'battleArmyItem'), [x, y] = at(n), w = n.convertToWorldSpaceAR(cc.v2(0, 0));
    const c = n.getComponent('BattleArmyItem');
    return {p: l.string, x, y, seen: !box || box.contains(w), army: c ? c.armyID : 0};
  });
  return {mine: units('Attackers'), foe: units('Defenders'), reserve, seled: one('Armyseled'), tip: one('powerTips')};
})()"""


def power(v):
    """'1.12M' / '943K' / '5.7M' as a number."""
    m = re.fullmatch(r"([\d.]+)\s*([KMBT]?)", (v or "").strip())
    return float(m[1]) * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}[m[2]] if m else 0.0


def battle_state(b):
    v = b.p.call("Runtime.evaluate", expression=BATTLE_JS, returnByValue=True)["result"].get("value") or {}
    used = re.fullmatch(r"(\d+)/(\d+)", v.get("seled", ""))
    for side in ("mine", "foe", "reserve"):
        for u in v.get(side, []):
            u["p"] = power(u["p"])
    v["full"] = bool(used) and used[1] == used[2]
    return v


def weak_lineup(b):
    """Fill the open NBattleMain with the weakest units in reserve, after taking off what is placed: a gathering
    team that leaves 主力's strong units home."""
    clear_lineup(b)
    for _ in range(20):
        st = battle_state(b)
        seen = [u for u in st.get("reserve", []) if u["seen"]]
        if st.get("full") or not seen:
            return st
        u = min(seen, key=lambda u: u["p"])
        b.click(u["x"], u["y"], wait=0.6)
    return battle_state(b)


LAND, NAVY = 1, 2      # armyID // 10000: 1 陆军, 2 海军, 3 空军; armyID % 1000 is the level


def type_ready(b, kind):
    """The open NBattleMain is full and no unit of kind left in reserve is stronger than the weakest placed: the last
    march's lineup of kind stands (the player: no need to set it again)."""
    st = battle_state(b)
    mine = st.get("mine") or []
    spare = [u["p"] for u in st.get("reserve", []) if u.get("army", 0) // 10000 == kind]
    return bool(st.get("full") and mine) and max(spare, default=0) <= min(u["p"] for u in mine)


def type_lineup(b, kind):
    """The open NBattleMain filled with the units of kind (LAND, NAVY) in reserve, highest level first, after taking
    off what is placed. True when any went in."""
    clear_lineup(b)
    placed = False
    for _ in range(30):
        st = battle_state(b)
        units = [u for u in st.get("reserve", []) if u["seen"] and u.get("army", 0) // 10000 == kind]
        if st.get("full") or not units:
            break
        u = max(units, key=lambda u: u["army"] % 1000)
        b.click(u["x"], u["y"], wait=0.5)
        placed = True
    return placed


def clear_lineup(b):
    """Tap every placed unit of the open NBattleMain back into reserve: the panel will not close over a lineup.
    True when there was one."""
    tapped = False
    for _ in range(20):
        mine = battle_state(b).get("mine") or []
        if not mine:
            break
        b.click(mine[0]["x"], mine[0]["y"], wait=0.5)
        tapped = True
    return tapped


AUTO_HUNT_JS = """(() => {
  // 自动打野 (a month-card perk): active while its time lasts, hunting while a queue of it is out. A queue stops for
  // good when 体力 runs out
  try { const M = __require('MonthCardController').default.Instance;
        return {active: !!M.autoHuntActive(), hunting: !!M.isAutoHunting()}; } catch (e) { return null; }
})()"""


def hammer(b):
    """体力 all goes to 战锤 rallies of our own (start_rallies), none to 黑暗军团 (the player: a 战锤 pays far more, 核心建筑设计图
    over twice as many for the same 体力). While a radar 攻击 task waits for a queue, or in the 联盟机甲 hours, none
    starts. The game's 自动打野 is no longer sent out again: a queue of it still out is the player's, nothing starts then."""
    global _hammer_last
    if time.time() - _hammer_last < HAMMER_EVERY or time.time() < _march_full_until:
        return
    if _radar_waiting:      # a radar 攻击 task gets the next free queue first, as in gather
        return log("hammer: a radar task waits for a march queue, not starting")
    if droid_time(b):       # queues kept free for its rally
        return log("hammer: 联盟机甲 time, queues kept for its rally")
    _hammer_last = time.time()
    auto = b.p.call("Runtime.evaluate", expression=AUTO_HUNT_JS, returnByValue=True)["result"].get("value")
    if auto and auto["active"] and auto["hunting"]:
        return log("hammer: 自动打野 is out, skipped")
    start_rallies(b)


RALLY_COST = 10            # 体力 a 战锤 rally of our own takes


def start_rallies(b):
    """体力 to 战锤 rallies of our own (hammer): 搜索 → 集结 → 战锤-4000 → 搜索 (the level as the player left it) → 集结 -10 → 琪琪 and one unit
    (rally_march). One strong unit beats it alone (a 92M unit, a 37.1M lv49). While 体力 covers a rally
    and a queue is free, at most 3. True when one went."""
    to_world(b)
    sent = 0
    for _ in range(3):
        energy = int(re.sub(r"\D", "", run_js(b, HUD_JS) or "") or 0)
        if energy < RALLY_COST or march_full(b) is not False:
            break
        if not start_rally(b):
            break
        sent += 1
        to_world(b)
    log(f"rally: {sent} 战锤 rallies of our own started")
    close_popups(b)
    return sent > 0


def start_rally(b):
    """One 战锤 rally of our own from the world map: 搜索 → 集结 → 战锤-4000 → 搜索 (the level as the player left it)
    → 集结 -10 → 琪琪 and one unit (rally_march). True when it went."""
    if not open_search(b, "toggle3", "集结"):
        log("rally: search panel did not open")
        return False
    t = find(b, "win", name="toggleItemMonster", text="战锤-4000")
    if t:
        b.click(t["x"], t["y"], wait=0.8)
    go = find(b, "win", name="btnFix", text="搜索")
    if not t or not go or "NWorldMapAssemblyEnemyComponent" not in press(b, go, wait=3.5):
        log("rally: no 战锤 found")
        close_popups(b)
        return False
    r = next((i for i in buttons(b, "win") if i["name"] == "Btn" and i["text"].startswith("集结")), None)
    if not r or "NBattleMain" not in press(b, r, wait=2.0):
        log(f"rally: 集结 did not open the lineup ({tips(b)[:60]})")
        close_popups(b)
        return False
    return rally_march(b, own=True)


def rally5(b):
    """连续战锤, a page job until its 停止 (the player): a 战锤 rally of our own (start_rally) whenever a march queue
    is free, 体力 as 连续打野 gets it (bag items, else diamonds up to HUNT5_BUY_MAX); the 金矿 collected
    every HUNT5_COLLECT. Nothing else runs meanwhile. Ends when 体力 cannot be had or HUNT5_FAILS rallies in a row
    did not go."""
    sent, fails, collected, note = 0, 0, 0.0, None
    while True:
        if time.time() - collected > HUNT5_COLLECT:
            collect(b)
            collected = time.time()
        to_world(b)
        out = march_out(b)
        if out is None or out[0] >= out[1]:
            idle(b, HUNT5_LOOK)
            continue
        e = energy(b)
        if not e or e[0] < RALLY_COST:
            if not refill_energy(b, RALLY_COST):
                note = "体力用完"
                break
            continue
        if start_rally(b):
            sent, fails = sent + 1, 0
            log(f"rally5: 战锤 rally started ({sent})")
        else:
            fails += 1
            if fails >= HUNT5_FAILS:
                note = "连续发起失败"
                break
        idle(b, HUNT5_LOOK)
    log(f"rally5: stopped, {note}, {sent} sent")
    close_popups(b)
    return f"{note}，发起{sent}次"


HUNT_TYPES = ("黑暗陆军", "黑暗海军", "黑暗空军")     # the 连续打野 jobs, one per kind


def hunt_search(b, level, kind):
    """In the open 搜索 panel: set the level and search. True when a 黑暗军团 of it shows."""
    shown = lambda: int(re.sub(r"\D", "", b.p.call("Runtime.evaluate", expression=LEVEL_JS, returnByValue=True)["result"].get("value") or "") or 0)
    for _ in range(40):                 # the slider stops at the highest level unlocked
        now = shown()
        name = "addButton" if now < level else "subButton" if now > level else None
        btn = name and find(b, "win", name=name)
        if not btn:
            break
        b.click(btn["x"], btn["y"], wait=0.3)
        if shown() == now:
            break
    go = find(b, "win", name="btnFix", text="搜索")
    if not go or "NWorldMapEnemy" not in press(b, go, wait=3.5):
        log(f"hunt: no lv{shown()} {kind} found")
        close_popups(b)
        return False
    return True


def open_hunt_search(b, kind, tag):
    """To the world map and the 搜索 panel's 敌军 tab on kind, once its 等级 row reads. False when the panel did not
    open."""
    to_world(b)         # a failed hunt_search closes its panel through close_popups, which goes home
    if not open_search(b, "toggle1", "敌军"):
        log(f"{tag}: search panel did not open")
        return False
    t = find(b, "win", name="toggleItemMonster", text=kind)
    if t:
        b.click(t["x"], t["y"], wait=0.8)
    for _ in range(10):     # the kind's level row comes back a moment after the switch: 等级 reads empty till then
        if re.search(r"\d", b.p.call("Runtime.evaluate", expression=LEVEL_JS, returnByValue=True)["result"].get("value") or ""):
            break
        time.sleep(0.3)
    return True


HUNT5_COST = 15             # 体力 of 攻击5次 with 琪琪 (-2 a fight): the button reads 25 without her
HUNT5_COLLECT = 600         # seconds between two 金矿 collections while the mode runs
HUNT5_BUY_MAX = 200         # diamonds at most for one 50 体力 buy (the price rises with each buy of the day)
HUNT5_LOOK = 15             # seconds between two looks at the march list
HUNT5_BLIND = 3             # looks in a row without the list before the mode goes to the world map itself
HUNT5_FAILS = 3             # sends in a row that did not go before the mode stops
ENERGY_PANEL_JS = r"""(() => {
  // the open 恢复体力 panel (BuyEnergyPanel): its 体力 items in the bag ([x, y, itemId, amount], the game lists them
  // first), the 钻石 cell, its 使用 and 购买 buttons, the next 50 体力's price (DATACONFIG 5041 by today's BuyTimes)
  const C = cc.js._registeredClassNames['BuyEnergyPanel'];
  const p = C && cc.director.getScene().getComponentsInChildren(C).find(x => x.node.activeInHierarchy);
  if (!p) return null;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const at = n => {
    if (!n || !n.activeInHierarchy) return null;
    const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = n.convertToWorldSpaceAR(cc.v2(0, 0));
    const k = cam.zoomRatio * r.height / d.height;
    return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)];
  };
  const U = __require('DataCenter').DATA.UserData, e = U._energys.find(x => x._type === 1);
  const items = (p.ItemList || []).filter(i => i !== p.SellItem && i.node.activeInHierarchy && i._ItemId)
    .map(i => [...(at(i.PropItemNode) || [0, 0]), i._ItemId, U.getItemAmount(i._ItemId)]).filter(i => i[0] && i[3] > 0);
  return {energy: [e.Point, e.PointMax], price: p.Price, gems: U.Resource.Gold, items,
          sell: p.SellItem ? at(p.SellItem.ShopItem) : null, use: at(p.BtnUse), buy: at(p.BtnBuy)};
})()"""


def idle(b, seconds):
    """Wait, answering the page's 停止 (b.check) every few seconds."""
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(3)
        b.check()


def energy_panel(b):
    return b.p.call("Runtime.evaluate", expression=ENERGY_PANEL_JS, returnByValue=True)["result"].get("value")


def refill_energy(b, need):
    """体力 up to need from the 恢复体力 panel (the 体力 bar's +): bag items first, one at a time; with none, 50 体力 for
    diamonds while the price is at most HUNT5_BUY_MAX (50, 200, 500, 500, then 1000 a buy, from 0 each day), counted in
    b.spent for watch_diamonds. True when 体力 reached need."""
    close_popups(b)
    to_world(b)
    add = find(b, "hud", name="AddEnergy")
    if not add:
        log("hunt5: 体力 + not on screen")
        return False
    b.click(add["x"], add["y"], wait=2.0)
    for _ in range(10):
        v = energy_panel(b)
        if not v:
            log("hunt5: 恢复体力 panel did not open")
            return False
        if v["energy"][0] >= need:
            close_popups(b)
            return True
        before = v["energy"][0]
        if v["items"]:
            x, y, item, n = v["items"][0]
            b.click(x, y, wait=0.8)
            v = energy_panel(b) or v
            if v["use"]:
                b.click(*v["use"], wait=2.0)
            log(f"hunt5: used 体力 item {item} ({n} in the bag)")
        elif v["price"] <= HUNT5_BUY_MAX and v["gems"] >= v["price"] and v["sell"]:
            b.click(*v["sell"], wait=0.8)
            v = energy_panel(b) or v
            if not v["buy"]:
                break
            b.click(*v["buy"], wait=2.0)
            ok = [i for i in buttons(b, "win") if i.get("text") in ("确定", "确认")]     # the first buy of a day asks
            if ok:
                b.click(ok[0]["x"], ok[0]["y"], wait=2.0)
            after = (energy_panel(b) or {}).get("energy", [before])[0]
            if after > before:
                b.spent += v["price"]
            log(f"hunt5: bought 50 体力 for {v['price']} 钻石, 体力 {before} -> {after}")
        else:
            log(f"hunt5: no 体力 item, next 50 体力 costs {v['price']} 钻石 (max {HUNT5_BUY_MAX}, have {v['gems']})")
            break
        if (energy_panel(b) or {}).get("energy", [before])[0] <= before:
            log("hunt5: 体力 did not rise")
            break
    close_popups(b)
    e = energy(b)
    return bool(e) and e[0] >= need


def hunt5_one(b, kind):
    """攻击5次 on kind at the highest level the search reaches, with 主力 (HUNT_HEROES) and 陆军 only. True when the march
    went, "away" while 主力 is out, "weak" when the game says 毫无胜算 or there are no 陆军 units, False otherwise."""
    if not open_hunt_search(b, kind, "hunt5"):
        return False
    if not hunt_search(b, 99, kind):     # the slider stops at the highest level unlocked
        return False
    attack = find(b, "win", name="continuousFightBtn")
    if not attack or not safe(attack):
        log("hunt5: no 攻击5次")
        close_popups(b)
        return False
    press(b, attack, wait=2.0)
    if march_refused(b) or "NBattleMain" not in wins(b):
        close_popups(b)
        return False
    if not heroes_ready(b, HUNT_HEROES):
        if len(pick_heroes(b, HUNT_HEROES)) < len(HUNT_HEROES):     # 主力 still out (a march of the player's too)
            log(f"hunt5: {'/'.join(HUNT_HEROES)} not home, waiting")
            clear_lineup(b)
            close_popups(b)
            return "away"
        guard_heroes(b)
    if not type_ready(b, LAND) and not type_lineup(b, LAND):
        log("hunt5: no 陆军 units home")
        clear_lineup(b)
        close_popups(b)
        return "weak"
    st = battle_state(b)
    if "毫无胜算" in st.get("tip", ""):
        log(f"hunt5: {kind} {st.get('tip')}, not sent")
        clear_lineup(b)
        close_popups(b)
        return "weak"
    went = send_march(b, guard=False, quick=False)      # guard_heroes ran above
    if not went:
        clear_lineup(b)
        close_popups(b)
    return went


def hunt5(b, kind):
    """打野模式, a page job until its 停止: 攻击5次 on kind (黑暗陆军, 黑暗海军, 黑暗空军) at its highest level with 主力 and
    tanks, the next one only once the mode's last hunt march is home and a queue is free (主力 out on a march of the
    player's: hunt5_one reads "away"); 体力 from bag items, else bought with diamonds up to HUNT5_BUY_MAX;
    the 金矿 collected every HUNT5_COLLECT. Nothing else runs meanwhile. Ends when 体力 cannot be had, the enemy is
    too strong, or HUNT5_FAILS sends in a row did not go."""
    sent, fails, blind, collected, note = 0, 0, 0, 0.0, None
    hunt_id = ""        # marchId of the mode's hunt out; "" while not known (on start, or not read after a send)
    while True:
        if time.time() - collected > HUNT5_COLLECT:
            collect(b)
            to_world(b)
            collected = time.time()
        # read the march list as it is: a window the player opened over the world map stays open
        cells, out = march_cells(b), march_out(b, data=False)   # None: not on the world map
        if out is None or out[0] and not cells:     # not on the world map, or the list hidden: no send, no buy
            blind += 1
            if blind >= HUNT5_BLIND:
                close_popups(b)
                to_world(b)
                blind = 0
            idle(b, HUNT5_LOOK)
            continue
        blind = 0
        # the mode's hunt out: wait till it is home. A join of 自动加入 or a 卡车 out does not hold the next send.
        # With its id not known, any march but a gathering one holds it; a team's march on its way to the field reads
        # as no gathering one till it gathers, so the teams' own marches (team_ids) are left out
        teams = set(team_ids().values())
        if hunt_id and hunt_id not in {c[2] for c in cells} or \
                hunt_id == "" and not any(not c[3] and c[2] not in teams for c in cells):
            hunt_id = None
        if hunt_id is not None or out[0] >= out[1]:
            idle(b, HUNT5_LOOK)
            continue
        e = energy(b)
        if not e or e[0] < HUNT5_COST:
            if not refill_energy(b, HUNT5_COST):
                note = "体力用完"
                break
            continue
        before = {c[2] for c in cells}
        went = hunt5_one(b, kind)
        if went is True:
            time.sleep(1.0)
            new = [c[2] for c in march_cells(b) if c[2] not in before and not c[3]]
            hunt_id = new[0] if len(new) == 1 else ""      # two new (a join started meanwhile): not told apart
            sent, fails = sent + 1, 0
            log(f"hunt5: {kind} attack 5 sent ({sent})")
            idle(b, HUNT5_LOOK)         # the march shows in the list a moment later
            continue
        if went == "away":
            idle(b, HUNT5_LOOK)
            continue
        if went == "weak":
            note = "打不过或没有坦克"
            break
        fails += 1
        if fails >= HUNT5_FAILS:
            note = "连续出征失败"
            break
        idle(b, HUNT5_LOOK)
    log(f"hunt5: stopped, {note}, {sent} sent")
    close_popups(b)
    return f"{note}，出征{sent}次"


TRUCK_EVERY = 1800
_truck_until = 0.0        # next look: TRUCK_EVERY on, or soon after the nearest truck on the road arrives
TRUCK_JS = r"""(() => {
  // 卡车争夺 我的卡车: each slot's state from which child is on: add (empty), reward (arrived), truck (on the road), lock
  const st = [cc.find('UICanvas')]; let node = null;
  while (st.length) { const n = st.pop(); if (n.name === 'TruckMainSendNode' && n.activeInHierarchy) { node = n; break; } st.push(...n.children); }
  const lay = node && node.getChildByName('New Layout');
  if (!lay) return null;
  const on = (c, k) => { const x = c.getChildByName(k); return !!(x && x.active); };
  return lay.children.map(c => on(c, 'rewardNode') ? 'reward' : on(c, 'AddNode') ? 'add' : on(c, 'LockNode') ? 'lock' : 'truck');
})()"""
DAILY_ROW_JS = r"""((title) => {
  // the 每日军情 row of a title (卡车争夺, 寻宝行会): its 前往 button's screen point is read by name afterwards
  const l = cc.find('UICanvas').getComponentsInChildren(cc.Label).find(l => l.node.activeInHierarchy && l.string === title);
  let n = l && l.node; while (n && !/^\d+$/.test(n.name)) n = n.parent;
  return n ? n.name : null;
})(%s)"""


DEEP_SEA_EVERY = 1800
_deep_sea_last = 0.0
DEEP_SEA_JS = """(() => {
  // 深海寻宝 (超值活动): its end and its 探测器 slots (s: 0 free, 1 out or done; et: when the one out is done), from
  // the activity data, so the panel opens only when a slot wants a press
  try { const A = __require('ActivityController').ActivityController.Instance.getActivityByActivityUIType('ActivityDeepSeaTreasure');
        const a = Array.isArray(A) ? A[0] : A, now = __require('DataCenter').DATA.ServerTime;
        return a ? {end: a.endtime, now, slots: ((a.extra || {}).slots || []).map(x => ({s: x.s, et: x.et}))} : null; } catch (e) { return null; }
})()"""
DEEP_SEA_HELD_JS = """(() => {
  // 深海1级、2级、3级（新）、传奇宝箱 held (3级 counts the old 3级 too)
  const U = __require('DataCenter').DATA.UserData, n = i => U.getItemAmount(i) || 0;
  return [n(2008071), n(2008072), n(2008073) + n(2008077), n(2008074)];
})()"""
DEEP_SEA_BAR_JS = """(() => {
  // 常规活动's calendar: the screen point of the 深海寻宝 bar (its label's middle), null when not listed
  const p = cc.find('UICanvas/PopLayer'); let hit = null;
  const f = n => { if (hit || !n.activeInHierarchy) return; const l = n.getComponent(cc.Label); if (l && l.string === '深海寻宝') hit = n; else n.children.forEach(f); };
  f(p);
  if (!hit) return null;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), cam = cc.Camera.findCamera(hit),
        cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = hit.convertToWorldSpaceAR(cc.v2(0, 0)), k = cam.zoomRatio * r.height / d.height;
  return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)];
})()"""


HANDLER_BTN_JS = """((cls, handler) => {
  // the screen point of the active button whose click handler is handler, inside the active component cls; null if none
  const C = cc.js._registeredClassNames[cls];
  const c = C && cc.director.getScene().getComponentsInChildren(C).find(x => x.node.activeInHierarchy);
  const btn = c && c.node.getComponentsInChildren(cc.Button).find(x => x.node.activeInHierarchy && x.interactable &&
    (x.clickEvents || []).some(e => e.handler === handler));
  if (!btn) return null;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize(), cam = cc.Camera.findCamera(btn.node),
        cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = btn.node.convertToWorldSpaceAR(cc.v2(0, 0)), k = cam.zoomRatio * r.height / d.height;
  return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)];
})"""
DEEP_BOX_JS = """(() => {
  // 我的宝箱's cells: the box (item level 1-4), how many are held, and the screen points of its 开启 (onOpenClick) and
  // 合成 (onMargeClick) buttons when they are inside the list's view
  const C = cc.js._registeredClassNames['ActivityDeepSeaTreasureItem'], U = __require('DataCenter').DATA.UserData;
  const T = __require('TableManager').TABLE, N = __require('TableName').TableName;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const at = n => { const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = n.convertToWorldSpaceAR(cc.v2(0, 0)),
                          k = cam.zoomRatio * r.height / d.height;
                    return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)]; };
  return cc.director.getScene().getComponentsInChildren(C).filter(c => c.node.activeInHierarchy && c._itemId).map(c => {
    const sv = c.node.parent && cc.director.getScene().getComponentsInChildren(cc.ScrollView).find(v => c.node.isChildOf(v.content));
    const box = sv && sv.content.parent.getBoundingBoxToWorld();
    const btn = h => { const x = c.node.getComponentsInChildren(cc.Button).find(x => x.node.activeInHierarchy &&
      (x.clickEvents || []).some(e => e.handler === h)); if (!x || box && !box.contains(x.node.convertToWorldSpaceAR(cc.v2(0, 0)))) return null;
      const p = at(x.node); return p[1] < r.bottom - 10 ? p : null; };   // the panel runs past the window's bottom
    return {item: c._itemId, level: Number((T.getTableDataById(N.ITEM, String(c._itemId)) || {}).level || 0),
            n: U.getItemAmount(c._itemId), open: btn('onOpenClick'), merge: btn('onMargeClick')};
  });
})()"""
DEEP_BOX_SCROLL_JS = """(() => {
  const C = cc.js._registeredClassNames['ActivityDeepSeaTreasureItem'];
  const it = cc.director.getScene().getComponentsInChildren(C).find(c => c.node.activeInHierarchy);
  const sv = it && cc.director.getScene().getComponentsInChildren(cc.ScrollView).find(v => it.node.isChildOf(v.content));
  if (sv) sv.END(0.3);
  return !!sv;
})()"""
DEEP_MERGE = 3          # boxes of a level one 合成 takes (the activity's type_para5)


def deep_sea_boxes(b, ended):
    """On the open 我的宝箱 tab: 合成 the 1级 and 2级 boxes three at a time (2级 into a 3级 or 传奇), 开启 every 3级 and
    传奇 (they merge no further), and once the activity has ended (ended: its 1-day claim time) 开启 what is left too
    (the player: merge all the way). One merge a press, the panel's slider left at 1."""
    done = []
    for _ in range(40):
        run_js(b, DEEP_BOX_SCROLL_JS.replace("END", "scrollToTop"))
        time.sleep(0.8)
        cells = run_js(b, DEEP_BOX_JS) or []
        top_work = any(c["level"] < 3 and c["n"] >= DEEP_MERGE for c in cells)
        if not top_work and any(c["n"] and c["open"] is None and (c["level"] >= 3 or ended) for c in cells):
            run_js(b, DEEP_BOX_SCROLL_JS.replace("END", "scrollToBottom"))     # the 3级 and 传奇 row: below the window
            time.sleep(0.8)
            cells = run_js(b, DEEP_BOX_JS) or []
        merge = next((c for c in cells if c["level"] < 3 and c["n"] >= DEEP_MERGE and c["merge"]), None)
        opens = next((c for c in cells if c["n"] > 0 and c["open"] and (c["level"] >= 3 or ended and not merge)), None)
        if merge:
            b.click(*merge["merge"], wait=1.5)
            go = run_js(b, f"{HANDLER_BTN_JS}('ActivityDeepSeaTreasureMargePanel', 'onMargeClick')")
            if not go:
                break
            b.click(*go, wait=2.0)
            done.append(f"合成{merge['level']}级")
        elif opens:
            b.click(*opens["open"], wait=1.5)
            go = run_js(b, f"{HANDLER_BTN_JS}('ActivityDeepSeaOpenTreasurePanel', 'onOpenAllClick')") or \
                run_js(b, f"{HANDLER_BTN_JS}('ActivityDeepSeaOpenTreasurePanel', 'onOpenOneClick')")
            if not go:
                break
            b.click(*go, wait=2.0)
            done.append(f"开启{opens['level']}级")
        else:
            break
        close_popups_until(b, "prefabActivityNew")
        t = find(b, "win", name="toggle", text="我的宝箱")
        if t:
            b.click(t["x"], t["y"], wait=1.5)
        if run_js(b, DEEP_BOX_JS) == cells:      # nothing changed: stop rather than press again
            break
    return done


def deep_sea(b):
    """深海寻宝 (常规活动 → 超值活动): keep the free 探测器 busy: a done one is claimed, a free one sent (探测, 6 hours, a
    深海1级 or 2级宝箱). Opened only when the activity data says a slot is free or done. 增加探测器 (diamonds) and the
    speed-up items are never pressed; the boxes are kept for merging (BAG_OPEN leaves them)."""
    global _deep_sea_last
    if time.time() - _deep_sea_last < DEEP_SEA_EVERY:
        return
    v = run_js(b, DEEP_SEA_JS)
    if not v or v["now"] >= v["end"] + 86400:
        return
    ended = v["now"] >= v["end"]
    boxes = run_js(b, DEEP_SEA_HELD_JS) or [0, 0, 0, 0]
    slot = not ended and any(x["s"] == 0 or x["s"] == 1 and 0 < x["et"] <= v["now"] for x in v["slots"])
    if not slot and not (boxes[0] >= DEEP_MERGE or boxes[1] >= DEEP_MERGE or boxes[2] or boxes[3] or ended and any(boxes)):
        return          # data only, read every round: a slot done is claimed at the next round, not up to 30 min late
    _deep_sea_last = time.time()
    close_popups(b)
    i = find(b, "hud", name="IconActivityRegular")
    if not i or "prefabActivityNew" not in press(b, i, wait=2.5):
        return log("deep sea: 常规活动 did not open")
    close_popups_until(b, "prefabActivityNew")      # it may reopen with the last activity's calendar card up
    bar = run_js(b, DEEP_SEA_BAR_JS)
    # the panel opens on the tab it was left on (联盟对决, 拯救难民...): the calendar with 深海寻宝 may be another one
    for t in [] if bar else [x for x in buttons(b, "win") if x.get("checked") is False and "toggleContainer/" in x["path"]]:
        b.click(t["x"], t["y"], wait=2.0)
        bar = run_js(b, DEEP_SEA_BAR_JS)
        if bar:
            break
    if bar:
        b.click(*bar, wait=2.0)
    go = find(b, "win", name="getBtn", text="前往")
    if not bar or not go:
        close_popups(b)
        return log("deep sea: 深海寻宝 not in the calendar")
    press(b, go, wait=3.0)
    pressed = []
    for _ in range(4 if slot else 0):
        btn = next((x for x in buttons(b, "win") if x["name"] == "button" and x["text"].strip() in ("探测", "领取") and safe(x)), None)
        if not btn:
            break
        after = press(b, btn, wait=2.0)
        pressed.append(btn["text"].strip())
        if after[-1:] != ["prefabActivityNew"]:       # a reward popup, or anything that asks: closed, never confirmed
            close_popups_until(b, "prefabActivityNew")
    t = find(b, "win", name="toggle", text="我的宝箱")
    if t:
        b.click(t["x"], t["y"], wait=1.5)
        pressed += deep_sea_boxes(b, ended)
    w = run_js(b, DEEP_SEA_JS)
    log(f"deep sea: pressed {pressed}, slots now {w and w['slots']}, boxes {run_js(b, DEEP_SEA_HELD_JS)}")
    close_popups(b)


def truck(b):
    """卡车争夺 (每日军情 on the world map): claim trucks that arrived (the slot shows a glowing gift), then send a
    truck from every empty slot: free 刷新 first, then 运送 → 一键上阵 → 出征. Trucks do not take a march queue.
    拦截 (attacking other players' trucks) never."""
    global _truck_until
    if time.time() < _truck_until:
        return
    _truck_until = time.time() + TRUCK_EVERY
    to_world(b)
    icon = find(b, "hud", path="dailyQuestNewNode/DailyQuestNode/icon")
    if not icon or "openBuildingViewPrefab" not in press(b, icon, wait=1.5):
        log("truck: 每日军情 did not open")
        return close_popups(b)
    row, go = daily_row(b, "卡车争夺")
    if not go or "TruckMainPanel" not in press(b, go, wait=3.0):
        log(f"truck: 卡车争夺 did not open (row {row}, button {go and (go['on'], go['x'], go['y'])})")
        return close_popups(b)
    mine = find(b, "win", name="toggle1")
    if mine:
        b.click(mine["x"], mine["y"], wait=1.5)
    claimed = sent = 0
    left = None
    for _ in range(10):
        state = b.p.call("Runtime.evaluate", expression=TRUCK_JS, returnByValue=True)["result"].get("value") or []
        slots = [i for i in buttons(b, "win") if i["path"].endswith("TruckMainSendNode/New Layout/Item")]
        if len(slots) != len(state):
            break
        k = next((n for n, v in enumerate(state) if v == "reward"), None)
        if k is not None:
            # the gift over the slot is the button; a tap on the truck itself does not claim
            gift = min((i for i in buttons(b, "win") if i["path"].endswith("New Layout/Item/rewardNode")),
                       key=lambda i: abs(i["x"] - slots[k]["x"]), default=slots[k])
            b.click(gift["x"], gift["y"], wait=2.0)
            close_popups_until(b, "TruckMainPanel")
            claimed += 1
            continue
        left = re.search(r"今日运输次数：\s*(\d+)\s*/", tips(b))       # the sends left today, 0/5 when used up
        k = next((n for n, v in enumerate(state) if v == "add"), None)
        if k is None or (left and left.group(1) == "0") or not truck_send(b, slots[k]):
            break
        sent += 1
    # a truck on the road shows its time to arrive (00:08:38) on its slot
    road = [int(t[1]) * 3600 + int(t[2]) * 60 + int(t[3]) for i in slots
            if (t := re.fullmatch(r"(\d+):(\d\d):(\d\d)", i["text"]))]
    if road:
        _truck_until = min(_truck_until, time.time() + min(road) + 30)
    # why it stopped: the slots (add, reward, truck, lock) against the Item buttons found, and the sends left today
    log(f"truck: claimed {claimed}, sent {sent}, slots={state} items={len(slots)} left={left.group(1) if left else None} "
        f"next in {int(_truck_until - time.time())}s")
    close_popups(b)


def daily_row(b, title):
    """The 前往 of a 每日军情 row (the window open), scrolled into view: (row, button or None). The list builds its
    rows as they scroll in: a row further down (寻宝行会) is not there until the list is dragged up."""
    import tools
    for _ in range(6):
        row = b.p.call("Runtime.evaluate", expression=DAILY_ROW_JS % json.dumps(title), returnByValue=True)["result"].get("value")
        if row:
            break
        tools.drag(b, (800, 650), (800, 250))
        time.sleep(1.0)
    go = row and next((i for i in buttons(b, "win") if i["path"].endswith(f"content/{row}/goBtn")), None)
    if go and not go["on"] and scroll_into_view(b, go, [i for i in buttons(b, "win") if i["on"]]):    # the row moved down
        go = next((i for i in buttons(b, "win") if i["path"].endswith(f"content/{row}/goBtn")), go)
    return row, go


TREASURE_EVERY = 600            # a 宝藏商店 stays open for about an hour
TREASURE_FILE = os.path.join(D, "treasure_shops.json")     # {shop id: its end time}: shops already looked through
TREASURE_DISCOUNT = 50          # buy a hero's 碎片 at this many percent off or more
_treasure_last = 0
TREASURE_JS = r"""((what) => {
  // 寻宝行会 信息板: the listed shops (what 'list'), or the open 宝藏商店's items (what 'shop'), with screen points
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const spot = n => { const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)),
                            w = n.convertToWorldSpaceAR(cc.v2(0, 0)), k = cam.zoomRatio * r.height / d.height;
                      return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)]; };
  const all = (n, name, out) => { if (n.name === name && n.activeInHierarchy) out.push(n); n.children.forEach(c => all(c, name, out)); return out; };
  const text = (n, name) => { const c = all(n, name, [])[0], l = c && c.getComponent(cc.Label); return l ? l.string : ''; };
  if (what === 'list') {
    const p = cc.find('UICanvas/PopLayer/UIFrameNone/CONTENT/TreasureMapMsgListPanel');
    if (!p || !p.activeInHierarchy) return null;
    // a cell is tapped at its middle: only one whose middle is well inside the list's view (cell, content, view)
    // the list builds only the cells near its view: more shops come in as it is dragged up, till off reaches max
    const sv = all(p, 'New ScrollView', [])[0], scroll = sv && sv.getComponent(cc.ScrollView);
    const cells = all(p, 'itemcell', []).map(n => { const t = n.getComponent('TreasureMapMsgItem')._tmpData || {},
                                                  v = n.parent.parent, y = n.getBoundingBoxToWorld().center.y,
                                                  // the view's own rect: its bounding box takes in the cells scrolled out
                                                  lo = v.convertToWorldSpaceAR(cc.v2(0, -v.anchorY * v.height)).y, hi = lo + v.height;
      return {id: String(t.id), end: t.endTime, type: t.type, xy: spot(n), seen: y > lo + 40 && y < hi - 40}; });
    return {cells, end: !scroll || scroll.getScrollOffset().y >= scroll.getMaxScrollOffset().y - 5};
  }
  const p = cc.find('UICanvas/PopLayer/UIFrameScreen/CONTENT/TreasureMapShopPanel');
  if (!p || !p.activeInHierarchy) return null;
  return all(p, 'prefabLimitedShopCellNode', []).filter(n => text(n, 'LabName')).map(n => ({
    name: text(n, 'LabName'), price: text(n, 'priceLabel'), off: text(n, 'discountLabel'), left: text(n, 'canBuyCountLabel'),
    xy: spot(all(n, 'itemButton', [])[0] || n)}));
})(%s)"""


OWNED_HEROES_JS = """(() => {
  // the names of the heroes the player has
  try { const L = __require('LocalManager').LOCAL;
        return HeroController.getInstance().getHaveHeroList().map(h => L.getText(h._name)); } catch (e) { return null; }
})()"""


def treasure_wanted(item, owned):
    """A 碎片 of a hero the player does not have yet (not the 万能 ones) at TREASURE_DISCOUNT percent off or more,
    still on sale today."""
    off = re.fullmatch(r"-(\d+)%", item["off"].strip())
    name = item["name"].strip()
    return (name.endswith("碎片") and "万能" not in name and name[:-2] not in owned and off
            and int(off.group(1)) >= TREASURE_DISCOUNT and not re.search(r"剩余\s*0", item["left"]))


def treasure_shop(b):
    """寻宝行会 (每日军情) 信息板 世界宝藏 宝藏商店: other players' shops. Each new one is opened once and its wanted
    items (treasure_wanted) bought, paid with diamonds as the player allowed; the shops looked through are kept in
    TREASURE_FILE so the next round opens only new ones."""
    global _treasure_last
    if time.time() - _treasure_last < TREASURE_EVERY:
        return
    _treasure_last = time.time()
    try:
        seen = json.load(open(TREASURE_FILE))
    except (OSError, ValueError):
        seen = {}
    seen = {k: v for k, v in seen.items() if v > time.time()}
    owned = b.p.call("Runtime.evaluate", expression=OWNED_HEROES_JS, returnByValue=True)["result"].get("value")
    if owned is None:       # unread, a hero already had could be bought: wait for the next round
        return log("treasure: heroes unreadable, skipped")
    icon = find(b, "hud", path="DailyQuestNode/icon")    # on the home island and the world map
    if not icon or "openBuildingViewPrefab" not in press(b, icon, wait=1.5):
        log("treasure: 每日军情 did not open")
        return close_popups(b)
    _, go = daily_row(b, "寻宝行会")
    if not go or "TreasureMapTaskNode" not in press(b, go, wait=2.5):
        log("treasure: 寻宝行会 did not open")
        return close_popups(b)
    msg = find(b, "win", name="msgButton")
    if not msg or "TreasureMapMsgListPanel" not in press(b, msg, wait=2.0):
        log("treasure: 信息板 did not open")
        return close_popups(b)
    for tab in ("ToggleContainer/toggle2", "ToggleContainer2/toggle2"):      # 世界宝藏, then 宝藏商店
        t = find(b, "win", path=tab)
        if not t:
            log(f"treasure: no {tab}")
            return close_popups(b)
        b.click(t["x"], t["y"], wait=1.5)
    js = lambda what: b.p.call("Runtime.evaluate", expression=TREASURE_JS % json.dumps(what),
                               returnByValue=True)["result"].get("value")
    looked, bought = 0, []
    for _ in range(30):
        shops = js("list")
        if not shops:
            break
        s = next((s for s in shops["cells"] if s["id"] not in seen and s["seen"]), None)
        if not s:                       # the new ones are further down, or not built yet: drag the list up
            if shops["end"]:
                break
            import tools
            tools.drag(b, (800, 650), (800, 450))
            time.sleep(1.0)
            continue
        if "TreasureMapShopPanel" not in press(b, {"x": s["xy"][0], "y": s["xy"][1]}, wait=2.5):
            log(f"treasure: shop {s['id']} did not open")
            break
        looked += 1
        items = js("shop") or []
        log(f"treasure: shop {s['id']}: " + ", ".join(f"{i['name']} {i['off'] or '原价'} {i['price']}" for i in items))
        for item in items:
            if not treasure_wanted(item, owned):
                continue
            if "prefabItemNumSelect" not in press(b, {"x": item["xy"][0], "y": item["xy"][1]}, wait=1.5):
                continue
            buy = find(b, "win", path="prefabItemNumSelect/New Node/buyButton")
            # the dialog's total must be the item's price: one piece, no surprise
            if buy and buy["text"].replace("购买", "").strip() == item["price"].strip():
                b.spent += int(item["price"]) if item["price"].strip().isdigit() else 0
                press(b, buy, wait=2.0)
                bought.append(f"{item['name']} {item['off']} {item['price']}钻")
            close_popups_until(b, "TreasureMapShopPanel")
        seen[s["id"]] = s["end"]
        json.dump(seen, open(TREASURE_FILE, "w"))
        close_popups_until(b, "TreasureMapMsgListPanel")
    log(f"treasure: looked through {looked} new shops, bought {bought or 'nothing'}")
    close_popups(b)


TRUCK_SEND_JS = """(() => {
  // the open TruckSendPanel: its truck's quality and the free 刷新 left today
  // found by its component, wherever the panel sits (a fixed path read null: no 刷新 ever ran)
  const C = cc.js._registeredClassNames['TruckSendPanel'];
  const c = C && cc.director.getScene().getComponentsInChildren(C).find(x => x.node.activeInHierarchy);
  const U = __require('DataCenter').DATA.UserData;
  return c && c._info ? {quality: c._quality, free: c._info.refreshFreeNumLeft || 0, tickets: U.getItemAmount(63001001) || 0} : null;
})()"""


TRUCK_TOP = 5       # orange, the best truck grade (escort_truck.grade)
TRUCK_TICKET_TRIES = 6     # 刷新券 (63001001) presses a truck after the free ones: escort_truck_refresh's 6th is orange


def truck_send(b, slot):
    """Send one truck from an empty slot of the open 我的卡车. True when it left."""
    b.click(slot["x"], slot["y"], wait=2.0)
    # 刷新 till orange (_quality 5 of 1-5, the top grade: the player) and only while free; the free 刷新 are shared
    # by the day's sends, so this truck takes its share: free left / sends left (this one included), rounded up
    st = lambda: b.p.call("Runtime.evaluate", expression=TRUCK_SEND_JS, returnByValue=True)["result"].get("value")
    v = st()
    left = re.search(r"今日运输次数：\s*(\d+)\s*/", tips(b))       # sends left today, this one included
    share = -(-v["free"] // max(1, int(left[1]))) if v and left else 0
    for _ in range(share):
        r = find(b, "win", name="btnRefresh")
        if not v or v["quality"] >= TRUCK_TOP or v["free"] <= 0 or not r or r["text"].strip() != "免费":
            break
        press(b, r, wait=1.5)
        w = st()
        log(f"truck: free 刷新, quality {v['quality']} -> {w and w['quality']}, free left {w and w['free']}")
        v = w
    # then 刷新券 till orange (the player): only while the panel reads tickets held, so a press never costs diamonds;
    # a box the press brings up is closed, never confirmed
    for _ in range(TRUCK_TICKET_TRIES):
        r = find(b, "win", name="btnRefresh")
        if not v or v["quality"] >= TRUCK_TOP or v["free"] > 0 or v["tickets"] <= 0 or not r:
            break
        if press(b, r, wait=1.5)[-1:] != ["TruckSendPanel"]:
            log(f"truck: 刷新 asked something, closed ({tips(b)[:60]})")
            close_popups_until(b, "TruckSendPanel")
            break
        w = st()
        if not w or w["tickets"] >= v["tickets"]:       # no ticket spent: not a ticket refresh
            break
        log(f"truck: 刷新券, quality {v['quality']} -> {w['quality']}, tickets left {w['tickets']}")
        v = w
    send = find(b, "win", name="btnSend", text="运送")
    after = press(b, send, wait=2.5) if send else []
    ok = find(b, "win", path="ConfirmPanel/New Layout/button_yes")
    if send and "NBattleMain" not in after and ok and ok["text"].strip() == "确定":   # 品质较低, 放弃刷新立即出发?
        after = press(b, ok, wait=2.5)
    if "NBattleMain" not in after:
        log(f"truck: no 运送 ({tips(b)[-40:]})")       # 今日运输次数 used up, for one
        close_popups_until(b, "TruckMainPanel")
        return False
    went = send_march(b, wait=2.5)
    if not went:
        close_popups_until(b, "TruckMainPanel")
    return went


ADVENTURE_EVERY = 1800
_adventure_last = 0.0


SKILL_CD_JS = """(i => {
  // seconds until 秘密武器's skill i is off cooldown, from PlayerSkillController (the bubble's cdnode is only
  // refreshed while the row is unfolded: it read ready right after 中枢壁垒 was used). null when locked
  let D = null; for (const n of ['GameData', 'DataCenter', 'DATA']) { try { const x = __require(n); if (x.DATA) { D = x.DATA; break; } } catch (e) {} }
  const P = __require('PlayerSkillController').default.getInstance();
  return D && P.getSkillDataBySkillId(i) ? P.getSkillCdTime(i) - D.ServerTime : null;
})"""


def skill_ready(b, i):
    """Skill i can be used. 援军定位 (2) holds up to 3 charges: the game's own count (getSkillUseEnableNum). The
    bubble's cdnode is not used: it is refreshed only while the row is unfolded, and read 'none left' for 8 hours
    with a charge waiting. 1 and 3 go by the game data."""
    if i == 2:
        n = b.p.call("Runtime.evaluate", expression="__require('PlayerSkillController').default.getInstance().getSkillUseEnableNum(2)",
                     returnByValue=True)["result"].get("value")
        return isinstance(n, int) and n > 0
    v = b.p.call("Runtime.evaluate", expression=f"{SKILL_CD_JS}({i})", returnByValue=True)["result"].get("value")
    return v is not None and v <= 0


def secret_skill(b, i):
    """The button of 秘密武器's skill i, its row unfolded by btn_skill (the glowing bubble by the mech) when folded;
    None when it does not show."""
    skill = lambda: find(b, "map", path=f"BtnSecretWeapon/skillnode/skill/layout/{i}")
    get = lambda: find(b, "map", name="btn_skill", path="BtnSecretWeapon/btn_skill")
    for _ in range(3):      # the row opens at once on a hit (onSkillClick); a tap while the map still glides misses
        if skill():
            break
        if not get() or not pan_to(b, get):
            log("secret weapon: not on the map")
            return None
        g = get()
        for _ in range(6):  # wait for the pan's glide to stop before tapping
            time.sleep(0.3)
            h = get()
            if h and (h["x"], h["y"]) == (g["x"], g["y"]):
                break
            g = h or g
        b.click(g["x"], g["y"], wait=1.0)
    s = skill()
    if not s:
        log("secret weapon: skill row did not unfold")
    return s


def airdrop_chests(b):
    """Tap every supply chest the airdrop left on the island (building_chest): one tap opens it, the reward panel is
    closed. The count opened."""
    import tools
    got = 0
    for _ in range(4):
        get = lambda: next((c for c in tools.all_buildings(b) if c.get("prefab") == "building_chest"), None)
        if not get() or not pan_to(b, get):
            break
        c = get()
        b.click(int(c["x"]), int(c["y"]) + 5, wait=2.0)
        if "rewardOutPanel" not in wins(b):
            break
        got += 1
        close_popups(b)
    return got


def secret_airdrop(b):
    """秘密武器 援军定位 while it has a charge (up to 3, one every 8 h): btn_skill (the glowing bubble by the mech)
    unfolds the three skills, the second one drops a supply chest on the island, which is then tapped open. 智能训练
    is tools.smart_train; 中枢壁垒 (a 60-minute shield, 48 h cooldown) is left to the player."""
    used = 0
    for _ in range(3):
        if not skill_ready(b, 2):
            break
        s = secret_skill(b, 2)
        if not s:
            break
        b.click(s["x"], s["y"], wait=6.0)       # the plane flies in and drops the chest
        if not airdrop_chests(b):
            log(f"airdrop: 援军定位 pressed, no chest landed {wins(b)} {tips(b)[:80]!r}")
            break
        used += 1
    left = airdrop_chests(b)        # one dropped earlier and not opened
    if used or left:
        log(f"airdrop: 援军定位 used {used}, chests opened {used + left}")
    close_popups(b)


def adventure(b):
    """远征行动: the gold truck (CollectNode) holds the idle reward; it shows only when something has piled up. 挑战 and
    快速战斗 are battles and are never pressed."""
    global _adventure_last
    if time.time() - _adventure_last < ADVENTURE_EVERY:
        return
    _adventure_last = time.time()
    get = lambda: find(b, "map", name="BtnAdventureEntrance")
    if not get() or not pan_to(b, get):
        return log("adventure: entrance not on the map")
    e = get()
    if "AdventureMainPanelNew" not in press(b, e, wait=3.0):
        return close_popups(b)
    truck = find(b, "win", name="CollectNode")
    if truck:
        press(b, truck, wait=2.0)
        # AdventureSweepRewardPanel has no close button that works: only 领取 dismisses it. Its node is named
        # buyButton, so press() would skip it as a paid button; the text is checked instead.
        take = next((i for i in buttons(b, "win") if "AdventureSweepRewardPanel" in i["path"]
                     and i["text"].strip() == "领取"), None)
        if take:
            b.click(take["x"], take["y"], wait=1.5)
    log(f"adventure: {'collected' if truck else 'nothing to collect'}")
    close_popups(b)


def scene_name(b):
    return b.p.call("Runtime.evaluate", expression="cc.director.getScene().name", returnByValue=True)["result"].get("value")


def rts_run(b):
    """One run of a 精英挑战 stage, already started. The squad runs by itself; standing in the middle wins the
    cleared stages, and now and then it steps right for 3 s to pick up the soldier bottles on the right lane. The
    pointer stays pressed for the whole run: dragging sideways steers. Ends on the result panel's 返回."""
    call = b.p.call
    cx, cy, x = 800, 700, 800

    def mouse(t, px):
        call("Input.dispatchMouseEvent", type=t, x=px, y=cy, button="none" if t == "mouseMoved" else "left", clickCount=1)

    mouse("mouseMoved", cx)
    mouse("mousePressed", cx)
    t0, held, result = time.time(), True, ""
    while scene_name(b) == "RTSGame3D" and time.time() - t0 < 240:
        back = find(b, "win", name="button_back")
        if back:
            result = result or ",".join(wins(b))       # RTSWinLuckyPanel on a win
            if held:
                mouse("mouseReleased", x)
                held = False
            b.click(back["x"], back["y"], wait=2.5)      # the first tap can land during the panel's animation
            continue
        tx = cx + 160 if int((time.time() - t0) / 3) % 3 == 0 else cx   # 3 s right, 6 s in the middle
        for k in range(1, 6):
            mouse("mouseMoved", x + (tx - x) * k / 5)
            time.sleep(0.03)
        x = tx
        time.sleep(0.8)
    if held:
        mouse("mouseReleased", x)
    return time.time() - t0, result


HERO_EVERY = 3600
_hero_last = 0.0


def hero_upstar(b):
    """英雄升星 with the fragments in hand (the red dot on 战斗力 points here). The list puts the heroes marked
    可升星 first; each is opened, 升星 tab, upStarBtn pressed while it carries its red dot. Fragments only."""
    global _hero_last
    if time.time() - _hero_last < HERO_EVERY:
        return
    _hero_last = time.time()
    h = find(b, "hud", name="btnHero")
    if not h or "HeroListPopup2023" not in press(b, h, wait=1.0):
        return log("hero upstar: hero list did not open")
    for _ in range(10):     # the list fills a moment after the window opens: read too early, it held no hero
        cells = [i for i in buttons(b, "win") if i["path"].endswith("HeroItem2026/frameBg")]
        if cells:
            break
        time.sleep(0.5)
    cells = cells[:tips(b).count("可升星")]
    stars = 0
    for c in cells:
        b.click(c["x"], c["y"], wait=1.5)
        tab = find(b, "win", name="toggle2")
        if tab and "HeroDetailPopup2024" in wins(b):
            b.click(tab["x"], tab["y"], wait=1.0)
            for _ in range(5):
                up = find(b, "win", name="upStarBtn")
                if not up or not up["red"] or not up["text"].startswith("升星") or PAID_TEXT.search(up["text"]):
                    break
                press(b, up, wait=2.0)
                stars += 1
                close_popups_until(b, "HeroDetailPopup2024")
        close_popups_until(b, "HeroListPopup2023")
    log(f"hero upstar: {stars} stars on {len(cells)} heroes")
    close_popups(b)


def hero_recruit(b):
    """Free pulls on every recruit tab. 招募1次 / 招募10次 cost tickets and are never pressed."""
    h = find(b, "hud", name="btnHero")
    if h and not h["red"]:
        return
    if not h or not press(b, h, wait=0.5):
        return log("hero recruit: hero list did not open")
    g = find(b, "win", name="getHeroBtn")
    if not g or "HeroRecruitPopupNew" not in press(b, g, wait=0.8):
        log("hero recruit: recruit page did not open")
        return close_popups(b)
    pulls = 0
    tabs = [i["name"] for i in buttons(b, "win") if "bottomNodes" in i["path"]]
    for name in tabs:
        # the chosen tab widens and moves its neighbours: find each one again before the tap
        t = next((i for i in buttons(b, "win") if "bottomNodes" in i["path"] and i["name"] == name), None)
        if not t:
            continue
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


LABEL_SPOT_JS = """((text) => {
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const l = cc.find('UICanvas').getComponentsInChildren(cc.Label).find(l => l.node.activeInHierarchy && l.string === text);
  if (!l) return null;
  const n = l.node, cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
  const w = n.convertToWorldSpaceAR(cc.v2((0.5 - n.anchorX) * n.width, (0.5 - n.anchorY) * n.height));
  const k = cam.zoomRatio * r.height / d.height;
  return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)];
})(%s)"""


def close_reward(b):
    """恭喜获得 (rewardOutPanel): tap its 点击继续 at the bottom once it shows. Its closeNode covers the screen and a tap
    in the middle lands on the item icons, which only show their detail."""
    end = time.time() + 5
    while time.time() < end:
        spot = b.p.call("Runtime.evaluate", expression=LABEL_SPOT_JS % json.dumps("点击继续"),
                        returnByValue=True)["result"].get("value")
        if spot:
            b.click(*spot, wait=0.2)
            return True
        time.sleep(0.25)
    return False


def close_popups_until(b, name):
    """Close windows from the top until the one named name is the top window again."""
    for _ in range(4):
        w = wins(b)
        if not w or w[-1] == name:
            return
        if w[-1] == "PropDetailPanelNew":   # an item's details (a score chest not reached or taken): no close of its own,
            b.click(800, 760, wait=0.2)     # the window's CLOSE below would shut the panel under it; a tap anywhere goes
            wait_change(b, w, 1.5)
            continue
        win = buttons(b, "win")
        # a named close first: BLOCK may be the backdrop of a window below (rewardOutPanel over BagPanel sat there for
        # four tries until close_popups pressed its closeNode)
        close = unlock_claim(w, win, [i for i in win if CLOSE_NAME.match(i["name"])]
                             or [i for i in win if i["name"] == "BLOCK"])
        if w[-1] == "MsgBox":
            close = [i for i in win if i["layer"] == "MsgBox" and i["text"] == "取消"]
        if not close:
            return
        if w[-1] == "rewardOutPanel" and close_reward(b):
            wait_change(b, w, 1.5)
            continue
        b.click(close[-1]["x"], close[-1]["y"], wait=0.2)
        wait_change(b, w, 1.5)


# bag items opened whenever the bag is: chests, diamond and food packs, recruit tickets. Not items that place something
# (加油站, 空投支援 put a building or troops on the base), move the city or need a target. 金币砰砰宝箱 only with
# 设置's 开金币砰砰宝箱 or while building or training is short of gold (bag_wanted): it gives more at a higher commander
# level. 自选 chests other than 科技道具自选箱 (BAG_PICK) and 技能自选箱 (SKILL_PICK) wait for the player: 自选兵种宝箱's choice window hung the step
BAG_OPEN = re.compile(r"^科技道具自选箱$|技能自选箱$|^(?!.*自选)(?!深海)(?!.*海藏箱)(.*(箱|招募券|抽卡券)$|.*抽奖|(钻石|粮食|石油)\d+K?$|雷达任务$)")
# 科技道具自选箱 asks which of four chests: the unit whose 作战指挥所 tech (单位等级) is lowest, as hq_tech last read
# it. Ties go to the first; with no reading yet (no unit_tech.json) the box waits for hq_tech
BAG_PICK = {"320000": "陆军科技宝箱", "321000": "海军科技宝箱", "322000": "空军科技宝箱"}
# 技能自选箱 (e.g. 3级稀有技能自选箱): the first of these its rows offer (the player: 出征上限, then the land army's)
SKILL_PICK = ("出征上限", "陆军攻击", "陆军增伤")
COIN_BOX = "金币砰砰宝箱"


def bag_wanted(b, name, coins=False):
    return bool(BAG_OPEN.search(name)) and (name != COIN_BOX or coins or b.on("coin_box"))
UNIT_TECH_FILE = os.path.join(D, "unit_tech.json")     # kept over restarts: the bag step runs before hq_tech
try:
    unit_tech = json.load(open(UNIT_TECH_FILE))         # tech id -> level, from the 作战指挥所 panel
except (OSError, ValueError):
    unit_tech = {}
PICK_JS = """(() => { const p = cc.find('UICanvas').getComponentInChildren('ItemSelectRewardPanel');
  const l = p && p.node.getComponentsInChildren(cc.Label).find(l => l.string.includes('%s') && l.node.activeInHierarchy);
  for (let n = l && l.node; n && n.parent; n = n.parent) if (n.parent.name === 'content') return n.name;
  return null; })()"""
PICK_OPEN_JS = """(() => { const p = cc.find('UICanvas').getComponentInChildren('ItemSelectRewardPanel');
  return !!(p && p.node.activeInHierarchy); })()"""
BAG_EVERY = 3600            # chests come in without the dot too: open the bag anyway after this many seconds
_bag_last = 0.0
BAG_NAME_JS = """(() => { for (const l of cc.find('UICanvas').getComponentsInChildren(cc.Label)) {
  const p = l.node.parent; if (l.node.activeInHierarchy && l.node.name === 'name' && p && p.name === 'New Layout'
  && p.parent && p.parent.name === 'selItemD') return l.string.trim(); } return ''; })()"""


MSGBOX_JS = """(() => { const m = cc.director.getScene().getComponentInChildren('MsgBoxComponent');
  return m && m.node.activeInHierarchy ? m.node.getComponentsInChildren(cc.Label).map(l => l.string).join(' ') : ''; })()"""
# a bag item's own 确认使用 box. It may name diamonds (钻石300 gives them); money, a paid offer or a cost is never confirmed
BAG_CONFIRM_BAD = re.compile(PAID_OFFER + r"|花费|消耗|支付")


def confirm_use(b):
    """Press 确定 on the 确认使用… box a bag item may ask. False when the box says anything about paying."""
    for _ in range(8):
        text = b.p.call("Runtime.evaluate", expression=MSGBOX_JS, returnByValue=True)["result"].get("value") or ""
        if text:
            break
        time.sleep(0.25)
    else:
        return True                     # no box: the item was used straight away
    yes = next((i for i in buttons(b, "win") if i["layer"] == "MsgBox" and i["text"] == "确定"), None)
    if "确认使用" not in text or BAG_CONFIRM_BAD.search(text) or not yes:
        log(f"bag: not confirming {text!r}")
        close_popups_until(b, "BagPanel")
        return False
    b.click(yes["x"], yes["y"], wait=1.0)
    return True


# the recruit page's ticket count (top right) and diamond count. The 招募1次 button reads "x1" even with no ticket
# left, so the count is what says a pull is free
RECRUIT_JS = """(() => { const p = cc.find('UICanvas/PopLayer'); let t = null, d = null;
  for (const l of p.getComponentsInChildren(cc.Label)) { if (!l.node.activeInHierarchy) continue;
    // the tickets left sit in TopNode; the 招募1次 / 招募10次 buttons carry nummain labels of their own (x1, x10)
    if (l.node.name === 'nummain' && (() => { for (let n = l.node; n; n = n.parent) if (n.name === 'TopNode') return true; })()) t = l.string; if (l.node.parent && l.node.parent.name === 'diamondNode') d = l.string; }
  return JSON.stringify([t, d]); })()"""


def recruit_with_tickets(b, n):
    """On the 高级招募 page the bag's 招募券 opens: 招募1次, at most n times, each only while a ticket is left and
    the diamonds stay where they were."""
    pulls, start = 0, None
    for _ in range(n):
        t, d = json.loads(b.p.call("Runtime.evaluate", expression=RECRUIT_JS, returnByValue=True)["result"]["value"])
        start = start or d
        if not (t or "").isdigit() or int(t) < 1 or d != start:
            break
        one = find(b, "win", name="button1Node")
        if not one or not re.fullmatch(r"招募1次 x1", one["text"].strip()):
            break
        after = press(b, one, wait=1.5)
        pulls += 1
        if len(after) > 1 and after[-1] != "HeroRecruitPopupNew":
            close_popups_until(b, "HeroRecruitPopupNew")
    return pulls


def pick_reward(b, box=""):
    """In a 自选 chest's choice window: for a 技能自选箱 the first SKILL_PICK row, else (科技道具自选箱) the lowest
    unit's chest (BAG_PICK); then 确定."""
    row_of = lambda name: b.p.call("Runtime.evaluate", expression=PICK_JS % name, returnByValue=True)["result"].get("value")
    if "技能自选箱" in box:
        row_name = next((r for r in map(row_of, SKILL_PICK) if r is not None), None)
    elif unit_tech:
        row_name = row_of(BAG_PICK[min(BAG_PICK, key=lambda k: unit_tech.get(k, 999))])
    else:
        return False
    row = next((i for i in buttons(b, "win") if row_name is not None
                and i["path"].endswith(f"content/{row_name}/desnode/btn")), None)
    if not row:
        return False
    b.click(row["x"], row["y"], wait=0.6)
    ok = find(b, "win", path="ItemSelectRewardPanel/useBtn")     # greyed out, so not a button, until a row is picked
    if not ok:
        return False
    press(b, ok, wait=1.0)
    return True


BAG_ITEMS_JS = """(() => {
  // the bag tab's items: every id in the list, and the ones fully inside the visible list with their screen point
  const p = cc.find('UICanvas/PopLayer/UIFrameScreen/CONTENT/BagPanel');
  if (!p || !p.activeInHierarchy) return null;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const at = (n, w) => { const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)),
    k = cam.zoomRatio * r.height / d.height;
    return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)]; };
  const items = p.getComponentsInChildren(cc.Component).filter(c => c._ItemId !== undefined && c.node.activeInHierarchy
    && c.node.name === 'PropItem' && c.node.parent.parent.parent.name === 'content');
  if (!items.length) return [];
  const view = items[0].node.parent.parent.parent.parent;      // the list's masked viewport
  const edge = f => at(view, view.convertToWorldSpaceAR(cc.v2(0, (f - view.anchorY) * view.height)))[1];
  const top = edge(1), bottom = edge(0);
  return items.map(c => { const [x, y] = at(c.node, c.node.convertToWorldSpaceAR(cc.v2(0, 0)));
    return {id: String(c._ItemId), n: c._itemCount, x, y, in: y > top + 25 && y < bottom - 25}; });
})()"""


def bag_items(b):
    return b.p.call("Runtime.evaluate", expression=BAG_ITEMS_JS, returnByValue=True)["result"].get("value") or []


def bag_selected(b):
    return b.p.call("Runtime.evaluate", expression=BAG_NAME_JS, returnByValue=True)["result"].get("value") or ""


BAG_AMOUNT_JS = """(() => { const e = cc.find('UICanvas').getComponentsInChildren(cc.EditBox)
  .find(x => x.node.activeInHierarchy && x.node.name === 'xEditBox'); return e ? parseInt(e.string) || 0 : 0; })()"""


def bag_amount(b):
    """The amount the bag's slider is set to (its xEditBox)."""
    return b.p.call("Runtime.evaluate", expression=BAG_AMOUNT_JS, returnByValue=True)["result"].get("value") or 0


BAG_DATA_JS = """(() => {
  // the 特殊 tab's items from the player's data, no bag opened: id, count, name, and IsNew, the flag behind the bag's
  // red dots (set when an item comes in or its count goes up, cleared once the bag shows its tab)
  const U = __require('DataCenter').DATA.UserData, T = __require('GameDefine').ItemTittleType, L = __require('LocalManager').LOCAL;
  return (U.getItemListByBagType(T.type_item) || []).map(x => ({id: String(x.ItemId), n: x.Amount, isNew: !!x.IsNew,
    name: x.Data ? L.getText(x.Data.name) : ''}));
})()"""


def bag_data(b):
    return b.p.call("Runtime.evaluate", expression=BAG_DATA_JS, returnByValue=True)["result"].get("value") or []


def use_bag_items(b, coins=False):
    """Backpack, 特殊 tab: open the chests (BAG_OPEN) that show the red dot, read from the player's data (IsNew) with
    their names, so the bag opens only for them and no other item is tapped (the player). Once an hour every chest,
    dot or not: a reload clears the dots. The slider goes to the full stack (金币砰砰宝箱: a third), one use per stack.
    coins: 金币不足 while building or training, so 金币砰砰宝箱 too even with 开金币砰砰宝箱 off. The names opened."""
    global _bag_last
    every = coins or time.time() - _bag_last >= BAG_EVERY
    data = bag_data(b)
    names = {d["id"]: d["name"] for d in data}
    pending = {d["id"] for d in data if d["n"] and (d["isNew"] or every) and bag_wanted(b, d["name"], coins)}
    if not pending and not every:       # hourly it opens anyway: use_soldiers and merge_parts work in the bag
        return []
    i = find(b, "hud", name="btnBag")
    if not i or "BagPanel" not in press(b, i, wait=0.5):
        log("bag: did not open")
        return []
    _bag_last = time.time()
    tab = find(b, "win", name="toggle1")       # the bag reopens on the tab last seen
    if tab:
        b.click(tab["x"], tab["y"], wait=0.8)
    import tools
    opened, done = [], set()
    for _ in range(30):
        found, count = None, 0
        everything = bag_items(b)
        wanted = [i for i in everything if i["id"] in pending and names.get(i["id"]) not in done
                  and opened.count(names.get(i["id"])) < 10]
        if not wanted:
            break
        for i in [i for i in wanted if i["in"]]:
            name = names[i["id"]]
            b.click(i["x"], i["y"], wait=0.5)
            for _ in range(6):      # the detail is redrawn a moment after the tap
                if bag_selected(b) == name:
                    break
                time.sleep(0.25)
            if bag_selected(b) == name:
                found, count = name, int(i["n"] or 0)
                break
            done.add(name)          # the detail names another item: leave it
        if not found:
            if not any(i["in"] for i in wanted):
                tools.drag(b, (800, 520), (800, 300))      # the rest of the tab is further down
                time.sleep(0.8)
                if [i["y"] for i in bag_items(b)] == [i["y"] for i in everything]:
                    break                                  # the bottom of the list
            continue
        use = find(b, "win", name="useBtn")
        h, add = find(b, "win", name="Handle"), find(b, "win", name="btn_add")
        if not use or use["text"].strip() != "使用" or not safe(use):
            done.add(found)
            continue
        # 金币砰砰宝箱: a third of the stack at a time (the player), the rest stays for later shortages
        want = max(1, count // 3) if found == COIN_BOX else count
        x0 = h and h["x"]       # the slider starts at 1
        for _ in range(6):      # the detail redraws after the tap and puts the slider back to 1: drag till it holds
            got = bag_amount(b)
            if not (h and add) or want <= got <= max(want, count // 2):
                break
            end = add["x"] - 15 if want >= count else x0 + (add["x"] - 15 - x0) * (want - 1) / max(1, count - 1)
            tools.drag(b, (h["x"], h["y"]), (round(end), h["y"]))
            time.sleep(0.5)
            h = find(b, "win", name="Handle")
        if found == COIN_BOX and bag_amount(b) > max(want, count // 2):
            log(f"bag: {COIN_BOX} slider at {bag_amount(b)} of {count}, not opened")
            done.add(found)
            close_popups_until(b, "BagPanel")
            continue
        if "HeroRecruitPopupNew" in press(b, use, wait=0.5):     # 招募券 open the recruit page instead
            opened.append(f"{found} x{recruit_with_tickets(b, count)}")
            done.add(found)
            close_popups_until(b, "BagPanel")
            continue
        if wins(b)[-1:] == ["UIFrameDialog2"] and b.p.call("Runtime.evaluate", expression=PICK_OPEN_JS,
                                                           returnByValue=True)["result"].get("value"):
            if not pick_reward(b, found):
                close_popups_until(b, "BagPanel")
                done.add(found)
                continue
        elif not confirm_use(b):
            done.add(found)
            continue
        wait_change(b, ["BagPanel"], 1.5)
        opened.append(found)
        if found == COIN_BOX:   # once per call: the next shortage opens the next third
            done.add(found)
        close_popups_until(b, "BagPanel")
    log(f"bag: opened {opened}, soldiers {use_soldiers(b)}, parts merged: {merge_parts(b)}")
    close_popups(b)
    return opened


def use_soldiers(b):
    """士兵 tab: units handed out as items (解锁新兵种's 领取士兵 and the like). 使用 puts them on owned land or sea
    tiles with no confirm box. The names used; stops when a use leaves the stack as it was (no tile free)."""
    import tools
    tab = find(b, "win", name="toggle2")
    if not tab:
        return []
    b.click(tab["x"], tab["y"], wait=0.8)
    used = []
    for _ in range(20):
        it = next((i for i in bag_items(b) if i["in"]), None)
        if not it:
            break
        b.click(it["x"], it["y"], wait=0.6)
        name = bag_selected(b)
        use = find(b, "win", name="useBtn")
        if not use or use["text"].strip() != "使用" or not safe(use):
            break
        h, add = find(b, "win", name="Handle"), find(b, "win", name="btn_add")
        if h and add:
            tools.drag(b, (h["x"], h["y"]), (add["x"] - 15, h["y"]))
            time.sleep(0.5)
        press(b, use, wait=1.0)
        close_popups_until(b, "BagPanel")
        left = next((i for i in bag_items(b) if i["id"] == it["id"]), None)
        if left and left["n"] == it["n"]:
            log(f"bag: {name} not used ({tips(b)[-60:]})")
            break
        used.append(f"{name} x{it['n'] - (left['n'] if left else 0)}")
    return used


def bag_merge(b):
    """The open BagPanel tab's 一键合成: it shows every 3-into-1 the tab's items allow (WareHouseMergePanel), then 合成.
    Free; True when it ran. Only items with a red dot or 3+ (the label starts with the count: '3 4级') are tapped:
    a tab with neither has nothing to merge."""
    import tools
    one = None
    many = lambda i: int((re.match(r"\s*(\d+)", i["text"]) or [0, "0"])[1]) >= 3
    # the list builds only the rows in view: 技能仓库 starts with a page of 专属 books held once or twice, the 3+
    # further down, so the list is dragged up till one shows
    for _ in range(8):
        items = [i for i in buttons(b, "win") if i["name"] == "PropItem"]
        for item in [i for i in items if i["red"] or many(i)]:
            b.click(item["x"], item["y"], wait=0.5)
            one = find(b, "win", name="composeAllBtn")
            if one:
                break
        if one or not items:
            break
        x = sorted(i["x"] for i in items)[len(items) // 2]
        top, low = min(i["y"] for i in items), max(i["y"] for i in items)
        tools.drag(b, (x, low), (x, top))
        time.sleep(1.2)
    if not one or "WareHouseMergePanel" not in press(b, one, wait=1.0):
        return False
    go = find(b, "win", name="mergeBtn")
    if not go or go["text"].strip() != "合成" or PAID_TEXT.search(tips(b)):
        close_popups_until(b, "BagPanel")
        return False
    press(b, go, wait=1.5)
    # skill books ask once more (TipsLayer ConfirmPanel 您是否确定一键合成？); nothing merges until its 确定
    ask = b.p.call("Runtime.evaluate", expression=tools.CONFIRM_JS, returnByValue=True)["result"].get("value")
    if ask:
        yes = next((i for i in buttons(b, "win") if i["name"] == "button_yes"), None)
        if not yes or "一键合成" not in ask or PAID_TEXT.search(ask):
            close_popups_until(b, "BagPanel")
            return False
        press(b, yes, wait=1.5)
    close_popups_until(b, "BagPanel")
    return True


def merge_parts(b):
    """强化 tab: its 一键合成 (bag_merge). Free; True when it ran."""
    tab = find(b, "win", name="toggle5")
    if not tab:
        return False
    b.click(tab["x"], tab["y"], wait=1.0)
    return bag_merge(b)


ARSENAL_EVERY = 3600
_arsenal_last = 0.0
ARSENAL_TABS = ("toggle", "toggle2", "toggle3")     # 陆军, 海军, 空军


def strengthen(b):
    """强化: parts get better by merging in the bag's 强化 tab (merge_parts, in the bag step); this step puts the
    best ones on. The 军火库's 一键安装 fills empty slots, swap_parts swaps in better parts, for each troop type. Free.
    Runs when the 军火库 button has a dot, otherwise once an hour."""
    global _arsenal_last
    btn = map_button(b, "BtnArmyEquipNew")
    if not btn or (not btn["red"] and time.time() - _arsenal_last < ARSENAL_EVERY):
        return
    _arsenal_last = time.time()
    if not pan_to(b, lambda: map_button(b, "BtnArmyEquipNew")):
        return log("strengthen: 军火库 button not on screen")
    btn = map_button(b, "BtnArmyEquipNew")
    b.click(btn["x"], btn["y"], wait=1.5)
    installed, replaced = [], []
    for name in ARSENAL_TABS:
        tab = find(b, "win", name=name)
        if not tab:
            continue
        b.click(tab["x"], tab["y"], wait=0.8)
        go = find(b, "win", name="allTakeOn")
        if go and go["text"].strip() == "一键安装" and go["on"]:
            press(b, go, wait=1.0)
            installed.append(tab["text"].split()[0])
        replaced += swap_parts(b, tab["text"].split()[0])
    log(f"strengthen: 一键安装 on {installed}, replaced {replaced}")
    close_popups(b)


ARSENAL_RED_JS = """(() => {
  // the open troop type's slots (Posnode/1..5) whose red dot (renpoint) is up: a better part is in stock
  const v = cc.director.getScene().getComponentInChildren('ArmyStrengthViewNew');
  const pos = []; const f = n => { if (n.name === 'Posnode') pos.push(n); n.children.forEach(f); }; v && f(v.node);
  return pos.length ? pos[0].children.filter(k => k.activeInHierarchy && (() => { const e = k.getChildByName('equipiotem');
    const r = e && e.getChildByName('renpoint'); return !!(r && r.activeInHierarchy); })()).map(k => k.name) : [];
})()"""
PART_PICK_JS = """(() => {
  // 部件列表's stock: the part the game marks 推荐 (recommendTip) for this slot
  const p = cc.director.getScene().getComponentInChildren('ArmyEquipListPopupNew');
  const s = p && p.node.activeInHierarchy && p.node.getComponentsInChildren(cc.ScrollView)[0];
  const k = s && s.content.children.find(c => c.activeInHierarchy && c.getChildByName('recommendTip')
    && c.getChildByName('recommendTip').activeInHierarchy);
  return k ? k.name : null;
})()"""
SAME_KIND_JS = """(() => {
  // 部件列表's stock: the best part of the kind on the slot, above its level (the game's getSameGroupMaxLevelItem,
  // red-dotted in the list); null when none
  const p = cc.director.getScene().getComponentInChildren('ArmyEquipListPopupNew');
  const r = p && p.node.activeInHierarchy && p.getSameGroupMaxLevelItem();
  return r ? String(r.ItemId) : null;
})()"""


ARMY_TYPES = {"陆军": 101, "海军": 201, "空军": 301}     # _armyEquips' _armyType of each 军火库 tab
EQUIPPED_JS = """((t, pos) => { const e = __require('DataCenter').DATA.UserData._armyEquips.find(x => x._armyType === t && x._pos === pos);
  return e ? e._itemId : null; })"""


def swap_parts(b, troop):
    """In the open troop type, each slot with a red dot: its 部件列表's 推荐 part, then 更换; with none, 升级, which
    folds same-level parts from stock into the one on. A 推荐 of another kind than the part on is passed over for the
    best part of the slot's kind in stock, else 升级. Both free, no confirm box. A full set shows 一键卸下 where
    一键安装 was, so a better part never goes on without this. A slot is retried while a press keeps working."""
    done, tried = [], set()
    for _ in range(10):
        k = next((k for k in b.p.call("Runtime.evaluate", expression=ARSENAL_RED_JS, returnByValue=True)["result"]
                  .get("value") or [] if k not in tried), None)
        if k is None:
            break
        slot = next((i for i in buttons(b, "win") if i["path"].endswith(f"Posnode/{k}/equipiotem/propitemnode/PropItem")),
                    None)
        if not slot or "ArmyEquipListPopupNew" not in press(b, slot, wait=1.0):
            tried.add(k)
            continue
        pick = b.p.call("Runtime.evaluate", expression=PART_PICK_JS, returnByValue=True)["result"].get("value")
        part = pick and next((i for i in buttons(b, "win") if i["path"].endswith(f"content/{pick}/unlockNode")), None)
        # the game's 推荐 goes by level only: a slot keeps the kind of part on it (the player picked 武器强化 for
        # attack over a higher 机动强化), Posnode k holding _armyEquips' _pos k + 1
        on = b.p.call("Runtime.evaluate", expression=f"{EQUIPPED_JS}({ARMY_TYPES.get(troop, 0)}, {int(k) + 1})",
                      returnByValue=True)["result"].get("value")
        if pick and on and int(pick) // 100 != int(on) // 100:
            same = b.p.call("Runtime.evaluate", expression=SAME_KIND_JS, returnByValue=True)["result"].get("value")
            part = same and next((i for i in buttons(b, "win") if i["path"].endswith(f"content/{same}/unlockNode")), None)
            log(f"strengthen: {troop}{k} 推荐 {pick} is another kind than {on}, kept the kind: {same if part else '升级'}")
            pick = part and same            # none on screen: 升级 below
        if pick and not part:       # 升级 is only for a slot with no 推荐 part in stock
            log(f"strengthen: {troop}{k} 推荐 part {pick} not on screen, skipped")
            tried.add(k)
            close_popups_until(b, "ArmyEquipAndScienceMainPanel")
            continue
        if part:
            b.click(part["x"], part["y"], wait=0.8)
        go = find(b, "win", name="replaceBtn", text="更换") if part else find(b, "win", name="upgradeBtn", text="升级")
        if go and safe(go):
            press(b, go, wait=1.2)
            done.append(f"{troop}{k} {go['text'].strip()}")
        else:
            tried.add(k)
        close_popups_until(b, "ArmyEquipAndScienceMainPanel")
    return done


PARTS_PLAN_JS = open(os.path.join(D, "parts.js")).read()   # also the page's 部件 panel
PRODUCT_POS_JS = """(id => {
  // the 强化部件 factory's list: the recipe's screen spot, whether it is inside the list's view, the one picked
  const p = cc.director.getScene().getComponentInChildren('ProductionFactoryPanelNew');
  if (!p || !p.node.activeInHierarchy) return null;
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const sc = n => { const cam = cc.Camera.findCamera(n), box = n.getBoundingBoxToWorld(), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)),
                          k = cam.zoomRatio * r.height / d.height;
    return [r.left + r.width / 2 + (box.x - cw.x) * k, r.left + r.width / 2 + (box.xMax - cw.x) * k,
            r.top + r.height / 2 - (box.y + box.height / 2 - cw.y) * k]; };
  const c = p._itemList.find(x => x.Data.id === id), v = sc(p.ItemContent.parent);
  if (!c) return { cur: p._currProduct && p._currProduct.id };
  const s = sc(c.node), x = (s[0] + s[1]) / 2;
  // the list is wider than the game's canvas: what lies past the canvas edge is cut off too
  const half = cc.view.getVisibleSize().width / 2 * r.height / d.height, mid = r.left + r.width / 2;
  const lo = Math.max(v[0], mid - half), hi = Math.min(v[1], mid + half);
  return { x: Math.round(x), y: Math.round(s[2]), in: x > lo + 20 && x < hi - 20, cur: p._currProduct && p._currProduct.id };
})"""
PARTS_EVERY = 3600
PARTS_MAX = 20       # makes a visit at most; the rest next hour
_parts_last = 0.0


def make_parts(b):
    """强化部件 factory (the map's BtnStrengthen): 1级强化部件宝箱 from 矿石残渣 (200 each, a random 1级 part), then
    3级 parts from the four stones (one each), the kind of PARTS_PLAN_JS's first todo slot, picked again after each.
    500 gold a make; no diamonds. Hourly, before the bag merges parts and 强化 fits them."""
    global _parts_last
    if time.time() - _parts_last < PARTS_EVERY:
        return
    _parts_last = time.time()
    plan = run_js(b, PARTS_PLAN_JS)
    boxes, threes = min(plan["boxes"], PARTS_MAX), min(plan["can3"], PARTS_MAX) if plan["todo"] else 0
    if not boxes and not threes:
        return
    close_popups(b)
    if not pan_to(b, lambda: map_button(b, "BtnStrengthen")):
        return log("parts: 强化部件 factory not on screen")
    btn = map_button(b, "BtnStrengthen")
    b.click(btn["x"], btn["y"], wait=2.0)
    if "ProductionFactoryPanelNew" not in wins(b):
        return log("parts: factory panel did not open")
    made = []
    for _ in range(boxes):
        if not make_one(b, 1):
            break
        made.append("1级宝箱")
    for _ in range(threes):
        plan = run_js(b, PARTS_PLAN_JS)
        if not plan["todo"] or plan["can3"] < 1:
            break
        top = plan["todo"][0]
        if not make_one(b, top["make"]):
            break
        made.append(f"{top['name']}3级 for {top['army']}槽{top['pos']}")
    log(f"parts: made {made}" if made else "parts: made nothing")
    close_popups(b)


def make_one(b, recipe):
    """Pick the recipe in the factory list (dragging the list until it shows) and press 制造 once; the reward
    window it may open is closed."""
    import tools
    for _ in range(4):
        at = run_js(b, f"{PRODUCT_POS_JS}({recipe})")
        if not at or "x" not in at:
            return log(f"parts: recipe {recipe} not in the list")
        if at["cur"] == recipe:
            break
        if at["in"]:
            b.click(at["x"], at["y"], wait=1.0)
            continue
        x0, x1 = (950, 650) if at["x"] > 800 else (650, 950)
        tools.drag(b, (x0, at["y"]), (x1, at["y"]))
        time.sleep(1.5)      # the list coasts on after the drag
    else:
        return log(f"parts: could not pick recipe {recipe}")
    go = find(b, "win", name="btnStart")
    if not go or go["text"].strip() != "制造" or not go["on"]:
        return log(f"parts: no 制造 button for recipe {recipe}")
    press(b, go, wait=1.5)
    close_popups_until(b, "ProductionFactoryPanelNew")
    return "ProductionFactoryPanelNew" in wins(b)


def run_js(b, expr):
    return b.p.call("Runtime.evaluate", expression=expr, returnByValue=True)["result"].get("value")


ELEMENT_NODES = (("爆破研究基础", "content/Item/"), ("穿透研究基础", "content/Item1/"), ("元素研究所", "topContent/leftnode/"),
                 ("电浆研究基础", "content/Item2/"))   # 特种属性研究中心's techs, in upgrade order: 爆破 for 陆军 and 空军
LEVEL_UP_JS = """(() => {
  // the open 提升 window: its title and the screen spot of its level-up button (handler onBtnLevelUp), when on
  const p = cc.director.getScene().getComponentInChildren('ElementScienceUpPop');
  if (!p || !p.node.activeInHierarchy) return null;
  const labels = p.node.getComponentsInChildren(cc.Label).filter(l => l.node.activeInHierarchy && l.string.trim());
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const btn = p.node.getComponentsInChildren(cc.Button).find(x => x.node.activeInHierarchy && x.interactable &&
    (x.clickEvents || []).some(e => e.handler === 'onBtnLevelUp'));
  let at = null;
  if (btn) { const cam = cc.Camera.findCamera(btn.node), box = btn.node.getBoundingBoxToWorld(), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)),
                   k = cam.zoomRatio * r.height / d.height;
    at = [Math.round(r.left + r.width / 2 + (box.center.x - cw.x) * k), Math.round(r.top + r.height / 2 - (box.center.y - cw.y) * k)]; }
  return { title: labels.length ? labels[0].string : '', at };
})()"""
ELEMENT_EVERY = 6 * 3600   # without a red dot on the tower; the dot says something can be raised
_element_last = 0.0


def element_up(b):
    """特种属性研究中心 (the map's BtnElementTower): raise each tech whose items are all in hand, in ELEMENT_NODES
    order. The techs cost their own items (研究日志, 元素反应器零件), no gold or diamonds; a short one shows 获取道具
    instead of the level-up button and is left. When the tower has a red dot, else every 6 hours."""
    global _element_last
    btn = map_button(b, "BtnElementTower")
    if not btn or (not btn["red"] and time.time() - _element_last < ELEMENT_EVERY):
        return
    _element_last = time.time()
    close_popups(b)
    if not pan_to(b, lambda: map_button(b, "BtnElementTower")):
        return log("element: 特种属性 tower not on screen")
    btn = map_button(b, "BtnElementTower")
    b.click(btn["x"], btn["y"], wait=2.0)
    if "ElementSciencePanel" not in wins(b):
        return log("element: panel did not open")
    raised = []
    for name, path in ELEMENT_NODES:
        node = find(b, "win", name="ItemBtn", path=path)
        if not node:
            continue
        b.click(node["x"], node["y"], wait=1.2)
        pop = run_js(b, LEVEL_UP_JS)
        if pop and pop["title"].startswith(name) and pop["at"]:
            b.click(*pop["at"], wait=1.5)
            raised.append(name)
        close_popups_until(b, "ElementSciencePanel")
    log(f"element: raised {raised}" if raised else "element: nothing to raise")
    close_popups(b)


HQ_LEVEL_JS = """(() => {
  // every tech's level in the open 作战指挥所: its LabLevel reads 33级
  const p = cc.find('UICanvas/PopLayer/HeadquartersPanelOld');
  const out = {}, f = n => { const l = n.getChildByName('BaseNode') && n.getChildByName('BaseNode').getChildByName('LabLevel');
    const m = l && l.getComponent(cc.Label) && /(\\d+)/.exec(l.getComponent(cc.Label).string); if (m) out[n.name] = Number(m[1]);
    n.children.forEach(f); };
  if (p) f(p);
  return out;
})()"""
HQ_EVERY = 3600       # the bubble stays up while nothing can be researched
GOLD_TECH = "310000"  # 金矿合成等级上限
_hq_last = 0.0


def hq_research(b, t):
    """Open tech t of the open 指挥所 panel and press its 研究科技 when no diamonds are asked. True when pressed."""
    b.click(t["x"], t["y"], wait=1.0)
    go = find(b, "win", name="btnResearch")
    if go and go["text"].strip() == "研究科技" and not PAID_TEXT.search(tips(b)):
        press(b, go, wait=1.5)
        return True
    return False


def hq_tech(b):
    """作战指挥所's bubble: some tech in it (合成上限, 单位等级, 建造等级) may be researchable. Each one is opened and
    researched with 研究科技, paid with gold and blueprints. 立即研究 costs diamonds and is never pressed; a tech
    short of blueprints shows 获取道具 instead and is skipped. 金矿合成上限 goes first (the player's order: the top
    building level first, then the rest, 单位等级 among them for more merges); a tech it cannot take does not hold the
    others back."""
    import tools
    global _hq_last
    if not map_button(b, "BtnHeadquarters") or time.time() - _hq_last < HQ_EVERY:
        return
    _hq_last = time.time()
    if not pan_to(b, lambda: map_button(b, "BtnHeadquarters")):
        return
    h = map_button(b, "BtnHeadquarters")
    b.click(h["x"], h["y"], wait=1.5)
    if "HeadquartersPanelOld" not in wins(b):
        return close_popups(b)
    done = []
    # the red dot marks a researchable tech; a research can light the next one, so the list is read again after each
    tried = set()
    for _ in range(10):         # the list fills in a moment after the panel opens
        if any(i["name"] == "ItemBtn" for i in read(b)["buttons"]):
            break
        time.sleep(0.5)
    gold = next((i for i in read(b)["buttons"] if i["name"] == "ItemBtn" and f"/{GOLD_TECH}/" in i["path"]), None)
    if gold and gold["on"]:     # 金矿合成上限 first
        if hq_research(b, gold):
            done.append(GOLD_TECH)
        close_popups_until(b, "HeadquartersPanelOld")
    for _ in range(40):
        items = [i for i in read(b)["buttons"] if i["name"] == "ItemBtn" and i["layer"] == "PopLayer" and i["red"]
                 and i["path"] not in tried]       # paths come shortened: the panel name is not in them
        if not items or "HeadquartersPanelOld" not in wins(b):
            break
        t = items[0]
        tried.add(t["path"])
        for _ in range(3):      # rows off screen (301000 on, or the top row once scrolled): drag them in
            if t["on"]:
                break
            up = t["y"] > 400
            tools.drag(b, (800, 640) if up else (800, 350), (800, 350) if up else (800, 640))
            time.sleep(0.8)
            t = next((i for i in read(b)["buttons"] if i["path"] == t["path"]), t)
        if not t["on"]:
            continue
        if hq_research(b, t):
            done.append(t["path"].split("/")[-3])
            tried.clear()
        close_popups_until(b, "HeadquartersPanelOld")
    lv = b.p.call("Runtime.evaluate", expression=HQ_LEVEL_JS, returnByValue=True)["result"].get("value") or {}
    unit_tech.update({k: v for k, v in lv.items() if k in BAG_PICK})
    json.dump(unit_tech, open(UNIT_TECH_FILE, "w"))
    log(f"hq tech: researched {done}, unit tech {unit_tech}")
    close_popups(b)


MINE_EVERY = 1800       # a dig takes 4 hours; this also catches a finished one within half an hour
_mine_last = 0.0

MINE_JS = """(() => {
  // 次元矿洞's slots: index and the label that tells their state (点击开采 = free for us, 盟友专属 = an ally's,
  // 指挥官50级解锁 = locked, a name and countdown = digging), and the free gather queues / digs left today
  const p = cc.find('UICanvas/PopLayer/UIFrameNone/CONTENT/MineCaveHomePanel');
  if (!p || !p.activeInHierarchy) return null;
  const all = [], f = m => { all.push(m); m.children.forEach(f); }; f(p);
  const c = all.find(n => n.name === 'content' && n.parent && n.parent.name === 'widgetnode');
  const nums = all.filter(n => n.parent && n.parent.name === 'progressNode' && n.activeInHierarchy)
    .flatMap(n => n.getComponentsInChildren(cc.Label)).map(l => l.string).filter(t => /^\\d+\\/\\d+$/.test(t));
  // each slot's mine (MineCaveHomeMineItem's _info → mine_cave row): star and type (1 金矿, 2 科技矿, 3 雷神矿, 4 农田,
  // 5 油田); free: 探测 left free today (MineCaveHomePanel's todayRefreshNum against DATACONFIG 1051's second number)
  const T = __require('TableManager').TABLE, N = __require('TableName').TableName, I = cc.js._registeredClassNames['MineCaveHomeMineItem'];
  const spec = k => { const m = I && k.getComponentsInChildren(I)[0], id = m && m._info && m._info.simpleInfo && m._info.simpleInfo.specId;
                      return (id && T.getTableDataById(N.mine_cave, String(id))) || {}; };
  const P = cc.js._registeredClassNames['MineCaveHomePanel'], pc = P && p.getComponent(P);
  const lim = Number(((T.getTableDataById(N.DATACONFIG, '1051') || {}).value || '').split('|')[1]) || 0;
  const free = pc && pc._info ? Math.max(0, lim - (pc._info.todayRefreshNum || 0)) : 0;
  return {slots: c ? c.children.filter(k => k.activeInHierarchy).map(k => ({i: k.name, star: spec(k).star || 0, type: spec(k).type || 0,
    level: spec(k).level || 0, yield: spec(k).collection || 0,
    open: k.getComponentsInChildren(cc.Label).some(l => l.node.activeInHierarchy && l.node.name === 'tips' && l.string === '点击开采')})) : [],
    nums, free};
})()"""
MINE_FREE_JS = """(() => {
  // 探测's free label is up (freeRefreshNode) and its paid one (diamondRefreshNode) is not: the panel's own reading
  const P = cc.js._registeredClassNames['MineCaveHomePanel'];
  const c = P && cc.director.getScene().getComponentsInChildren(P).find(x => x.node.activeInHierarchy);
  return !!(c && c.freeRefreshNode && c.freeRefreshNode.activeInHierarchy && !(c.diamondRefreshNode && c.diamondRefreshNode.active));
})()"""
MINE_GOOD_STAR = 5      # 探测 (free tries only) runs while no mine we can dig is this good: 5 stars dig twice what 2 do
MINE_TYPE_ORDER = (2, 1, 3, 5, 4)   # same yield: 科技矿 (technology items) first, then 金矿, 雷神矿, 油田, 农田


def mine_probe(b, skipped):
    """探测 (btnfresh) on the open MineCaveHomePanel while its free tries last and no mine we can dig (open and not in
    skipped, the slots mine_cave found no free heroes for) has MINE_GOOD_STAR stars: it re-rolls the stars of every
    idle mine (ours cannot be locked). Never a paid one: the panel must show its free label (MINE_FREE_JS), the tries
    stop at the free count read first, and a box the press brings up is closed, never confirmed."""
    tries, cap = 0, None
    for _ in range(8):
        v = b.p.call("Runtime.evaluate", expression=MINE_JS, returnByValue=True)["result"].get("value")
        mine = [x for x in (v or {}).get("slots", []) if x["open"] and x["i"] not in skipped]
        cap = v.get("free", 0) if v and cap is None else cap
        if not v or not mine or max(x["star"] for x in mine) >= MINE_GOOD_STAR or v.get("free", 0) <= 0 or tries >= cap:
            break
        btn = find(b, "win", name="btnfresh")
        if not btn or not b.p.call("Runtime.evaluate", expression=MINE_FREE_JS, returnByValue=True)["result"].get("value"):
            break           # the button has no text: the free label next to it says a try is free
        if press(b, btn, wait=2.0)[-1:] != ["MineCaveHomePanel"]:
            # a ConfirmPanel (TipsLayer) with mine_cave81: the game asks it on the first 探测 (marking it asked as it
            # shows) and before a paid one, same text both times, so it is closed and this round probes no more
            log(f"mine: 探测 asked something, closed ({tips(b)[:60]})")
            close_popups_until(b, "MineCaveHomePanel")
            break
        time.sleep(1.5)
        tries += 1
    if tries:       # after the 8th try the loop ends without reading the stars it rolled
        v = b.p.call("Runtime.evaluate", expression=MINE_JS, returnByValue=True)["result"].get("value") or v
        stars = [x["star"] for x in (v or {}).get("slots", []) if x["open"]]
        log(f"mine: 探测 {tries} times, our mines now {sorted(stars, reverse=True)}")


MINE_READY_JS = """(() => {
  // the open dig's 派遣条件 (SSR / 星级 / 等级 counts) are met by the heroes picked: the game's own flag
  // found by class: it sits in a second UIFrameNone next to MineCaveHomePanel's, which cc.find's path would hit first
  const C = cc.js._registeredClassNames['MineCaveHomeMineDetailPanel'];
  const c = C && cc.director.getScene().getComponentsInChildren(C).find(x => x.node.activeInHierarchy);
  return !!(c && c._isCanSendArmy);
})()"""


MINE_KEEP_JS = """((names) => {
  // 自动布阵 takes the lowest heroes that meet the 派遣条件 from the open dig's _heroList: mark names unusable there
  // (this panel's own list, nothing is sent) so it picks others
  const C = cc.js._registeredClassNames['MineCaveHomeMineDetailPanel'], L = __require('LocalManager').LOCAL;
  const c = C && cc.director.getScene().getComponentsInChildren(C).find(x => x.node.activeInHierarchy);
  if (!c) return 0;
  const off = (c._heroList || []).filter(h => names.indexOf(L.getText(h.heroData._name)) >= 0);
  off.forEach(h => { h.isCanUse = false; });
  return off.length;
})"""


def mine_cave(b):
    """次元矿洞 (BtnDimNode in the base): claim finished digs (btnReceive), then send heroes to every slot that shows
    点击开采, the biggest yield first (level and stars, then MINE_TYPE_ORDER): 自动布阵 → 派遣, while one of the cave's own dig queues (not
    march queues) is free and digs are left today. Free. Before each dig, 探测 while none left idle has
    MINE_GOOD_STAR stars (mine_probe), with its free tries only: past them it costs 勋章 and is never pressed."""
    global _mine_last
    if time.time() - _mine_last < MINE_EVERY:
        return
    _mine_last = time.time()
    if not pan_to(b, lambda: map_button(b, "BtnDimNode")):
        return
    if "MineCaveHomePanel" not in press(b, map_button(b, "BtnDimNode"), wait=2.0):
        log("mine: 次元矿洞 did not open")
        return close_popups(b)
    time.sleep(1.5)     # the slots slide in: a tap before they settle opens nothing
    claimed = sent = 0
    for _ in range(5):
        got = next((i for i in buttons(b, "win") if i["path"].endswith("mineNode/btnReceive") and i["on"]), None)
        if not got:
            break
        press(b, got, wait=1.5)
        close_popups_until(b, "MineCaveHomePanel")
        claimed += 1
    helps = 0       # the green arrow over a dig of ours: asks the alliance to speed it up (free, 10 helps a dig)
    for i in [i for i in buttons(b, "win") if i["path"].endswith("mineNode/btnMyHelp") and i["on"]]:
        press(b, i, wait=1.0)
        helps += 1
    if helps:
        log(f"mine: asked the alliance for help on {helps} digs")
    v, skipped = None, set()
    # the most a dig yields (mine_cave.collection) first: it grows with level more than with stars (6级2星 1200,
    # 1级5星 600), and digs a day are capped (the player: high level and high stars)
    rank = lambda x: (-x["yield"], -x["star"], MINE_TYPE_ORDER.index(x["type"]) if x["type"] in MINE_TYPE_ORDER else 9)
    for _ in range(5):
        v = b.p.call("Runtime.evaluate", expression=MINE_JS, returnByValue=True)["result"].get("value")
        if not v or any(n.startswith("0/") for n in v["nums"]):     # no free queue, or no digs left today
            break
        # before each dig: a mine being dug is no longer idle, so 探测 now re-rolls only what is left (the player:
        # take the 5-star one, then probe on for the next)
        mine_probe(b, skipped)
        v = b.p.call("Runtime.evaluate", expression=MINE_JS, returnByValue=True)["result"].get("value") or v
        k = next((x["i"] for x in sorted(v["slots"], key=rank) if x["open"] and x["i"] not in skipped), None)
        slot = k is not None and next((i for i in buttons(b, "win")
                                       if i["path"].endswith(f"content/{k}/mineItem/btn")), None)
        if not slot or "MineCaveHomeMineDetailPanel" not in press(b, slot, wait=1.5):
            break
        auto, go = find(b, "win", name="ButtonUp", text="自动布阵"), find(b, "win", name="Buttonsend", text="派遣")
        if auto:
            b.p.call("Runtime.evaluate", expression=f"{MINE_KEEP_JS}({json.dumps(list(MINE_KEEP))})")
            press(b, auto, wait=1.2)
        if not b.p.call("Runtime.evaluate", expression=MINE_READY_JS, returnByValue=True)["result"].get("value"):
            log(f"mine: slot {k} needs heroes we have free ({tips(b)[-60:]})")      # e.g. SSR 0/2: ours are digging
            close_popups_until(b, "MineCaveHomePanel")
            skipped.add(k)      # each slot has its own 派遣条件: the next one may be met
            continue
        if not go or "MineCaveHomeMineDetailPanel" in press(b, go, wait=2.0):
            log(f"mine: slot {k} not sent ({tips(b)[-40:]})")
            close_popups_until(b, "MineCaveHomePanel")
            break
        sent += 1
    log(f"mine: claimed {claimed}, sent {sent}, queues/digs {v and v['nums']}")
    mine_science(b)
    close_popups(b)


MINE_SCIENCE_JS = """(() => {
  // 次元科技's bottom card: 本次消耗经验值 cur/next of the tech the game has selected
  const t = cc.find('UICanvas').getComponentsInChildren(cc.Label).find(l => l.node.activeInHierarchy && l.string === '本次消耗经验值：');
  if (!t) return null;
  const v = {}; t.node.parent.getComponentsInChildren(cc.Label).forEach(l => { v[l.node.name] = l.string; });
  return {cur: Number(v.cur), next: Number(v.next)};
})()"""


def mine_science(b):
    """次元科技 from the open MineCaveHomePanel: 研究科技 on the tech the game selects (the next one along the tree) while
    the 矿洞经验 covers its cost. Paid with that 经验 only."""
    sci = find(b, "win", name="btnScience")
    if not sci or "MineCaveSciencePanel" not in press(b, sci, wait=2.0):
        return
    done = 0
    for _ in range(5):
        c = b.p.call("Runtime.evaluate", expression=MINE_SCIENCE_JS, returnByValue=True)["result"].get("value")
        go = find(b, "win", name="btnGo", text="研究科技")
        if not c or not go or not c["next"] or c["cur"] < c["next"]:
            break
        press(b, go, wait=1.5)
        close_popups_until(b, "MineCaveSciencePanel")
        done += 1
    log(f"mine: 次元科技 researched {done}, 经验 {c and c['cur']}/{c and c['next']}")


HERO_SKILL_EVERY = 3600
_hero_skill_last = 0.0

HERO_SKILL_JS = r"""(() => {
  // 英雄技能 from the game's own data: each hero's slots in its active skill group (slot n opens at level|star from
  // DATACONFIG 3700902; slot 0 takes the hero's own 专属 or a general skill, the rest general or battle skills) and
  // the skill books in the bag (ITEM type 42: para1 the skill, level its level)
  const T = __require('TableManager').TABLE, N = __require('TableName').TableName, L = __require('LocalManager').LOCAL;
  let DATA = null;
  for (const n of ['GameData', 'DataCenter', 'DATA']) { try { const m = __require(n); if (m.DATA) { DATA = m.DATA; break; } } catch (e) {} }
  const H = window.HeroController && HeroController.getInstance();
  if (!H || !DATA) return null;
  const open = ((T.getTableDataById(N.DATACONFIG, '3700902') || {}).value || '').split(',').map(s => s.split('|').map(Number));
  let lineup = []; try { lineup = H.getSaveMarchHero() || []; } catch (e) {}
  const heroes = H.getHaveHeroList().map(h => {
    const list = (h.getSkillsListByIndex ? h.getSkillsListByIndex(h.SkillsIndex) : h._firstSkillList) || [];
    return {id: h._id, name: L.getText(h._name), star: h._star, lv: h._level, lineup: lineup.indexOf(h._id) >= 0,
      slots: open.map(([lv, star], n) => ({n, open: h._level >= lv && h._star >= star, skill: (list[n] || {}).skillId || 0}))};
  });
  const items = T.getTableGroup(N.ITEM), books = [];
  for (const k in items) {
    const r = items[k];
    if (r.type !== 42) continue;
    const n = DATA.UserData.getItemAmount(r.id);
    if (!n) continue;
    const sk = T.getTableDataById(N.HEROSKILL, r.para1) || {};
    books.push({item: r.id, n, name: L.getText(r.name), skill: Number(r.para1), level: r.level, q: r.quality,
      type: sk.skill_type || 0, hero: sk.hero_id || 0});
  }
  return {heroes, books};
})()"""
COMPOSE_NEED = 3        # DATACONFIG 20018: three books of one skill and level make the next level


def skill_plan(state):
    """What the skill books should do, from HERO_SKILL_JS. Only open, empty slots of the active group are filled: a
    learnt skill is never replaced. Heroes in the saved march lineup go first, then by star and level. Slot 0 takes
    the hero's own 专属 (skill_type 3) or else a general skill (type 4); the others a battle or general skill (2, 4).
    A book goes to the best free one by quality, then level. Every three of one skill and level are merged first, and
    only the books left over are equipped; a merged book is planned once the bag holds it."""
    books = {b["item"]: dict(b) for b in state["books"]}
    plan = []
    for b in books.values():
        k = b["n"] // COMPOSE_NEED if b["level"] < 10 else 0
        plan += [("合成", None, b)] * k
        b["n"] -= k * COMPOSE_NEED
    heroes = sorted(state["heroes"], key=lambda h: (not h["lineup"], -h["star"], -h["lv"]))
    for h in heroes:
        have = {s["skill"] for s in h["slots"]}
        for slot in [s for s in h["slots"] if s["open"] and not s["skill"]]:
            fits = [b for b in books.values() if b["n"] > 0 and b["skill"] not in have and (
                (b["type"] == 3 and b["hero"] == h["id"]) or b["type"] == 4 if slot["n"] == 0 else b["type"] in (2, 4))]
            if not fits:
                continue
            best = max(fits, key=lambda b: (b["type"] == 3, b["q"], b["level"]))
            best["n"] -= 1
            have.add(best["skill"])
            plan.append(("装备", (h["name"], slot["n"]), best))
    return plan


def merge_skill_books(b):
    """背包 → 英雄 → 技能仓库, then its 一键合成 (bag_merge), which merges every kind of book at once."""
    i = find(b, "hud", name="btnBag")
    if not i or "BagPanel" not in press(b, i, wait=1.0):
        return log("hero skills: bag did not open")
    t = find(b, "win", name="toggle4", text="英雄")
    if t:
        b.click(t["x"], t["y"], wait=1.0)
    t = next((i for i in buttons(b, "win") if i["name"] == "toggle2" and i["text"] == "技能仓库"), None)
    if t:
        b.click(t["x"], t["y"], wait=1.2)
    log(f"hero skills: books merged with 一键合成: {bool(t) and bag_merge(b)}")
    close_popups(b)


def hero_skills(b):
    """Plan the skill books (skill_plan) and log it; a plan with a 合成 merges them all with 一键合成 (merge_skill_books).
    Equipping stays read-only: that window has not been seen with a free slot, so nothing is pressed for it."""
    global _hero_skill_last
    if time.time() - _hero_skill_last < HERO_SKILL_EVERY:
        return
    _hero_skill_last = time.time()
    state = b.p.call("Runtime.evaluate", expression=HERO_SKILL_JS, returnByValue=True)["result"].get("value")
    if not state:
        return log("hero skills: no hero data")
    plan = skill_plan(state)
    waiting = [f"{h['name']}{h['star']}星" for h in state["heroes"] if h["lineup"] and not any(s["open"] for s in h["slots"])]
    log(f"hero skills: {len(state['books'])} books, plan "
        f"{[(a, w, f'{x['name']} {x['level']}级') for a, w, x in plan] or 'none'}, lineup heroes with no open slot {waiting}")
    if any(a == "合成" for a, _, _ in plan):
        merge_skill_books(b)


CARD_JS = r"""(() => {
  // 至尊永久卡: the price the store would charge now (store price, else the price table) and the game's own discount mark
  const EC = __require('ExchangeController').ExchangeController, E = EC.Instance, id = EC.FOREVER_CARD;
  const c = E.getExchangeConfigById(id);
  if (!c) return null;
  return {price: E.getPriceByConfig(id, false), off: c.off || 0, canBuy: !!E.isForeverCardCanBuy()};
})()"""
CARD_EVERY = 3600
CARD_FILE = os.path.join(D, "card_price.json")   # {"normal": price first seen}
_card_last = 0


def card_watch(b):
    """Tell the user (a Mac notification) when 至尊永久卡 costs less than its normal price, the one first seen. Never
    opens the shop or presses anything."""
    global _card_last
    if time.time() - _card_last < CARD_EVERY:
        return
    _card_last = time.time()
    c = b.p.call("Runtime.evaluate", expression=CARD_JS, returnByValue=True)["result"].get("value")
    if not c or not c["canBuy"] or not c["price"]:
        return
    seen = json.load(open(CARD_FILE)) if os.path.exists(CARD_FILE) else {}
    normal = seen.setdefault("normal", c["price"])
    cheap = c["price"] < normal or c["off"] > 0
    if cheap and seen.get("told") != c["price"]:
        seen["told"] = c["price"]
        msg = f"至尊永久卡现在 {c['price']} 日元（平时 {normal}）"
        bot.notify(msg, "Top War")
    elif not cheap:
        seen.pop("told", None)
    json.dump(seen, open(CARD_FILE, "w"))
    log(f"card: 至尊永久卡 {c['price']} (normal {normal}, off {c['off']}){', told the user' if cheap else ''}")


STORES = {"车库": 2700, "船坞": 2800, "机场": 2900}    # group ids; one each, they hold troops and merge them in place
store_room = {}          # group -> [(used, capacity)] per store, from the last store_merge


STORE_EVERY = 300          # expand and merge_all both merge the stores: once in a round is enough
_store_last = {}


def store_merge(b, groups=None):
    """车库、船坞、机场: 一键合成 merges every pair stored inside, 全体收起 takes the troops on the ground in, then
    merge again, until nothing merges. Free. Each store's 储存空间 lands in store_room."""
    import tools
    for name, group in STORES.items():
        if groups is not None and group not in groups:
            continue
        if not getattr(b, "in_job", False) and time.time() - _store_last.get(group, 0) < STORE_EVERY:
            continue                    # merged a moment ago this round; a page job always runs
        _store_last[group] = time.time()
        rooms = []          # store_room keeps the last reading when this one fails (smart_kinds goes by it)
        for sid in [j["id"] for j in tools.all_buildings(b) if j["group"] == group]:
            unit = lambda: next((j for j in tools.all_buildings(b) if j["id"] == sid), None)
            if not pan_to(b, unit):
                continue
            u = unit()      # its own button floats just above it and opens it
            btn = min((i for i in buttons(b, "map") if "BtnWareHorse" in i["path"]),
                      key=lambda i: (i["x"] - u["x"]) ** 2 + (i["y"] - u["y"]) ** 2, default=None)
            if not btn or abs(btn["x"] - u["x"]) > 40 or abs(btn["y"] - u["y"]) > 60:
                log(f"store: {name} has no button")
                continue
            b.click(btn["x"], btn["y"], wait=1.2)
            if "WareHouseNPanel" not in wins(b):
                log(f"store: {name} did not open")
                close_popups(b)
                continue
            merges = 0
            for _ in range(4):
                got = store_one_click(b)
                hold = next((i for i in buttons(b, "win") if i["name"] == "holdupBtn" and i["text"].strip() == "全体收起"), None)
                if hold:
                    press(b, hold, wait=1.2)
                got += store_one_click(b)
                merges += got
                if not got:
                    break
            store_prune(b, name, group)
            room = re.search(r"储存空间[:：]\s*(\d+)\s*/\s*(\d+)", tips(b))
            if room:
                rooms.append((int(room[1]), int(room[2])))
            log(f"store: {name} merged {merges} rounds, room {room[0] if room else '?'}")
            close_popups(b)
        if rooms:
            store_room[group] = rooms


STORE_JS = """(() => {
  // the open store's troops (level, state 2 = still being trained, march 1 = out) and its on-screen cells by troop id
  const p = cc.find('UICanvas/PopLayer/WareHouseNPanel');
  if (!p || !p.activeInHierarchy) return null;
  const cs = p.getComponentsInChildren(cc.Component);
  const panel = cs.find(c => c.__classname__ === 'WareHouseNPanel');
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const at = (n, w) => { const cam = cc.Camera.findCamera(n), cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)),
    k = cam.zoomRatio * r.height / d.height;
    return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)]; };
  // only cells whose whole tile shows inside the list (a cut-off one at the edge may not take the tap)
  const view = p.getComponentsInChildren(cc.ScrollView)[0].content.parent;      // the masked viewport
  const edge = f => at(view, view.convertToWorldSpaceAR(cc.v2(0, (f - view.anchorY) * view.height)))[1];
  const top = edge(1), bottom = edge(0);
  const cells = cs.filter(c => c.__classname__ === 'WareHouseNPanelCell' && c.node.activeInHierarchy && c._ArmyData)
    .map(c => { const [x, y] = at(c.node, c.node.convertToWorldSpaceAR(cc.v2(0, 0))); return {id: String(c._ArmyData._id), x, y}; })
    .filter(c => c.y > top + 60 && c.y < bottom - 60);
  return {troops: panel._tableDataSource.map(x => ({id: String(x._id), level: x._data.level, state: x._state, march: x._march})), cells};
})()"""


def store_prune(b, name, group):
    """Delete stored troops that will never find a partner, by tools.lone_levels with store and ground counted
    together; marching and just-trained ones stay. 编辑, tick them, 删除, 确定. Free."""
    if not b.on("prune"):          # 设置 删除配不上对的兵和建筑, off by default: a rebuild costs a lot (the player)
        return 0
    import tools
    kind = next(k for k, g in tools.STORE.items() if g == group)
    v = b.p.call("Runtime.evaluate", expression=STORE_JS, returnByValue=True)["result"].get("value")
    made = [i["level"] for i in tools.buildings(b, tools.FACTORY[kind])]
    if not v or not v["troops"] or not made:
        return 0
    levels = [t["level"] for t in v["troops"]] + [i["level"] for i in tools.buildings(b, kind)]
    top, floor = max(levels), min(made)
    lone = tools.lone_levels(levels, floor)
    doomed = {t["id"]: t["level"] for t in v["troops"] if t["level"] in lone and t["state"] == 0 and not t["march"]}
    if not doomed:
        return 0
    edit = next((i for i in buttons(b, "win") if i["text"] == "编辑"), None)
    if not edit:
        return 0
    press(b, edit, wait=1.0)
    picked = set()
    for _ in range(12):             # the list keeps the lowest at its bottom: scroll down a page at a time
        v = b.p.call("Runtime.evaluate", expression=STORE_JS, returnByValue=True)["result"].get("value") or {"cells": []}
        for c in v["cells"]:
            if c["id"] in doomed and c["id"] not in picked:
                b.click(c["x"], c["y"], wait=0.6)
                picked.add(c["id"])
        if len(picked) == len(doomed):
            break
        tools.drag(b, (800, 650), (800, 300))
        time.sleep(0.8)
    chosen = re.search(r"已选单位[:：]\s*(\d+)", tips(b))
    dele = next((i for i in buttons(b, "win") if i["name"] == "deleteBtn" and i["text"] == "删除"), None)
    if not picked or not chosen or int(chosen[1]) != len(picked) or not dele:
        log(f"store: {name} prune: picked {len(picked)} of {sorted(doomed.values())}, selection {chosen and chosen[1]}; not deleting")
        close_popups_until(b, "WareHouseNPanel")
        return 0
    press(b, dele, wait=1.0)
    yes = tools.delete_confirm(b, "删除此部队")
    if not yes:
        close_popups_until(b, "WareHouseNPanel")
        return 0
    press(b, yes, wait=1.2)
    log(f"store: {name} deleted {len(picked)}: {sorted(doomed[i] for i in picked)}, best lv{top}, factories lv{floor}")
    return len(picked)


def store_one_click(b):
    """一键合成 in the open store: the preview page's 合成, when there is something to merge. 1 when it merged."""
    go = next((i for i in buttons(b, "win") if i["name"] == "mergeBtn" and i["text"].strip() == "一键合成"), None)
    if not go:
        return 0
    press(b, go, wait=1.2)
    ok = next((i for i in buttons(b, "win") if i["name"] == "mergeBtn" and i["text"].strip() == "合成"), None)
    if not ok or PAID_TEXT.search(tips(b)):
        close_popups_until(b, "WareHouseNPanel")
        return 0
    press(b, ok, wait=2.0)
    close_popups_until(b, "WareHouseNPanel")     # 解锁新兵种 and the like
    return 1


ALLIANCE_EVERY = 900
_alliance_last = 0.0
HELP_BADGE_JS = """(() => { const n = cc.find('UICanvas').getComponentsInChildren(cc.Sprite)
  .find(s => s.node.name === 'helpRewardTips'); return !!(n && n.node.activeInHierarchy); })()"""


def alliance_achievements(b):
    """联盟 → 成就 (below the fold of the card grid): 领取 on every reached achievement. The number of claims."""
    close_popups(b)
    a = find(b, "hud", name="btnAlliance")
    if not a or "AllianceMainPanelNew" not in press(b, a, wait=1.2):
        return 0
    c = next((i for i in read(b)["buttons"] if i["text"].endswith("成就") and i["name"].isdigit()), None)
    if c and not c["on"]:
        scroll_into_view(b, c, buttons(b, "win"))
        c = next((i for i in buttons(b, "win") if i["text"].endswith("成就")), None)
    if not c or "AllianceAchevementPrefab" not in press(b, c, wait=1.5):
        return 0
    n = 0
    for _ in range(30):
        g = next((i for i in read(b)["buttons"] if i["name"] == "getBtn" and i["text"].strip() == "领取"), None)
        if not g or not g["on"] and not scroll_into_view(b, g, buttons(b, "win")):
            break
        if not g["on"]:     # dragged into view: read its new spot
            continue
        press(b, g, wait=1.0)
        close_popups_until(b, "AllianceAchevementPrefab")
        n += 1
    return n


MAP_ORDER_FILE = os.path.join(D, "map_order.json")


def map_order_watch(b):
    """联盟 → 地图指令: the leader's latest map mark (「we will move our base here」 and its time). A new one is logged
    as 「alliance: NEW MAP ORDER」 for the player to look at: a move of the alliance's base means a 迁城 to follow,
    which is left to the player."""
    close_popups(b)
    a = find(b, "hud", name="btnAlliance")
    if not a or "AllianceMainPanelNew" not in press(b, a, wait=1.2):
        return
    c = next((i for i in buttons(b, "win") if i["text"].startswith("地图指令")), None)
    if not c:
        return
    press(b, c, wait=1.5)
    m = re.search(r"地图指令 (?:\d+:\d+:\d+ )?(.+?\d{4}年\d+月\d+日 [\d:]+)", tips(b))     # a timed mark leads with its countdown
    if not m:
        return
    try:
        last = json.load(open(MAP_ORDER_FILE)).get("order")
    except (OSError, ValueError, AttributeError):
        last = None
    if m.group(1) != last:
        json.dump({"order": m.group(1)}, open(MAP_ORDER_FILE, "w"), ensure_ascii=False)
        if last is not None:
            log(f"alliance: NEW MAP ORDER: {m.group(1)}")


ASK_PICK_JS = """(() => {
  // the 请求帮助 item picked in AllianceHelpSelectPanel_New (_CurrItemId → ALLIANCE_HELP row): [help_type,
  // reward_param, rewards_num as the HUD shows it]. help_type 1 an item, 2 金币, 3 troops (reward_param 101 陆军, 201 海军, 301 空军); the row is the
  // one for the commander's level
  const C = cc.js._registeredClassNames['AllianceHelpSelectPanel_New'];
  const c = C && cc.director.getScene().getComponentsInChildren(C).find(x => x.node.activeInHierarchy);
  if (!c || !c._CurrItemId) return null;
  const T = __require('TableManager').TABLE, N = __require('TableName').TableName;
  const r = T.getTableDataById(N.ALLIANCE_HELP, String(c._CurrItemId)) || {};
  return r.help_type ? [r.help_type, r.reward_param, __require('GameTools').default.GetLargeNumberShow(r.rewards_num)] : null;
})()"""


def ask_help(b):
    """联盟帮助's 请求帮助 (one request open at a time, 10 a day): troops (the player: at 55 金币 is 2.38bb, a minute of
    the 金矿; 核心建筑设计图 19), of the kind whose store has the most free room (tools.store_free; 空军 when none read).
    Tapping an item picks it; the pick is read from the panel (ASK_PICK_JS)."""
    import tools
    free = {k: tools.store_free(k) for k in ("战车", "船", "飞机")}
    kind = max(free, key=lambda k: free[k] if free[k] is not None else -1) if any(v is not None for v in free.values()) else "飞机"
    want = [3, {"战车": 101, "船": 201, "飞机": 301}[kind]]
    r = find(b, "win", name="btnAskHelp")
    if not r or "AllianceHelpSelectPanel_New" not in press(b, r, wait=1.5):
        return False
    coin, pick = None, None     # the 金币 item's amount, logged with the gold held (the player compares them)
    picked = lambda: b.p.call("Runtime.evaluate", expression=ASK_PICK_JS, returnByValue=True)["result"].get("value") or []
    for i in [i for i in buttons(b, "win") if i["name"] == "PropItem"]:
        b.click(i["x"], i["y"], wait=0.6)
        v = picked()
        if v[:1] == [2]:
            coin = v[2]
        if v[:2] == want:
            pick = (i, v[2])
    if pick:
        b.click(pick[0]["x"], pick[0]["y"], wait=0.6)
        if picked()[:2] == want:
            gold = b.p.call("Runtime.evaluate", expression="__require('GameTools').default.GetLargeNumberShow("
                            "__require('DataCenter').DATA.UserData._resourceData._coin)", returnByValue=True)["result"].get("value")
            log(f"alliance: 请求帮助 {kind} x{pick[1]}, the 金币 item {coin or 'not read'}, gold held {gold}")
            d = find(b, "win", name="dazaoBtn")
            return bool(d) and "AllianceHelpSelectPanel_New" not in press(b, d, wait=1.5) and kind
    log(f"alliance: 请求帮助 {kind} troops not picked" if pick else f"alliance: no 请求帮助 item for {kind} troops")
    close_popups_until(b, "AllianceHelpPanel_New2")
    return False


def alliance(b):
    """联盟帮助 帮助全部, 领取奖励 of a filled request and a new 请求帮助, and 联盟礼物 一键领取. Runs on the icon's red dot
    or its gift-box badge (helpRewardTips: a filled request), and every ALLIANCE_EVERY anyway: gifts from the
    alliance's 战锤 rallies come every few minutes. The alliance shop is never opened."""
    global _alliance_last
    a = find(b, "hud", name="btnAlliance")
    badge = b.p.call("Runtime.evaluate", expression=HELP_BADGE_JS, returnByValue=True)["result"].get("value")
    if a and not a["red"] and not badge and time.time() - _alliance_last < ALLIANCE_EVERY:
        return
    _alliance_last = time.time()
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
        r = find(b, "win", name="btnReceive", text="领取奖励") if card == "联盟帮助" else None
        if r:
            press(b, r, wait=1.5)
            close_popups_until(b, "AllianceHelpPanel_New2")
            done.append("领取奖励")
        kind = card == "联盟帮助" and ask_help(b)
        if kind:
            done.append(f"请求帮助 {kind}")
        rare = find(b, "win", name="toggle2", text="稀有礼物") if card == "联盟礼物" else None
        if rare:        # 稀有礼物, other members' gift-pack purchases: free to take, on their own tab
            press(b, rare, wait=1.0)
            got = 0     # this tab has no 一键领取: each gift its own 领取
            for _ in range(20):
                w = next((i for i in buttons(b, "win") if i["text"].strip() == "领取" and safe(i)), None)
                if not w:
                    break
                press(b, w, wait=1.0)
                close_popups_until(b, "AllianceGiftPanel")
                got += 1
            if got:
                done.append(f"稀有礼物 x{got}")
    n = alliance_achievements(b)
    if n:
        done.append(f"成就 x{n}")
    map_order_watch(b)
    log(f"alliance: {done}")
    close_popups(b)


def mail(b):
    """Mail groups with a red dot: 一键领取 if there, then 全部已读."""
    m = find(b, "hud", name="btnMail")
    if m and not m["red"]:
        return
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


RADAR_ALERT_JS = r"""(() => {
  // the radar's map button shows a bubble or a red dot when a task waits
  // every building has its own BtnLayout, and cc.find only descends into the first child of a name
  const ui = cc.find('Canvas/HomeMap/BuildingUINode');
  const n = ui && ui.children.map(l => l.getChildByName('BtnRadar')).find(x => x && x.activeInHierarchy);
  if (!n) return false;
  return n.getComponentsInChildren(cc.Sprite).some(s => s.node.activeInHierarchy && s.node.opacity > 50 &&
    (/qipao|hongdian|red/i.test(s.node.name) || (s.spriteFrame && /hongdian|red_?point/i.test(s.spriteFrame.name))));
})()"""
RADAR_EVERY = 360           # some tasks come without the bubble: look anyway after this many seconds
_radar_last = 0.0


def radar(b, max_tasks=8):
    global _radar_last
    alert = b.p.call("Runtime.evaluate", expression=RADAR_ALERT_JS, returnByValue=True)["result"].get("value")
    if not alert and time.time() - _radar_last < RADAR_EVERY:
        return
    _radar_last = time.time()
    return radar_tasks(b, max_tasks)


def radar_tasks(b, max_tasks):
    """Radar tasks: claim finished ones; 救援 / 互助 / 攻击 the rest (radar energy only).
    The power boost is pressed only while it says 免费; refresh and speed-up buttons never."""
    if not open_radar(b):
        log("radar: panel did not open")
        return close_popups(b)
    s = find(b, "win", name="scanBtn")
    if s and "免费" in s["text"]:
        press(b, s, wait=1.0)
        log("radar: free power boost")
    global _radar_waiting, _radar_store
    m = re.search(r"雷达储存任务数\s*(\d+)\s*/\s*(\d+)", tips(b))
    _radar_store = (int(m[1]), int(m[2])) if m else _radar_store
    sent, tried, waiting = 0, set(), False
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
        if act["text"].startswith("攻击") and march_full(b):
            log(f"radar: task {t['name']} needs a march, queues full")
            waiting = True
            if not open_radar(b):
                break
            continue
        press(b, act, wait=1.0)
        if march_refused(b):
            close_popups(b)
            if not open_radar(b):
                break
            continue
        if not act["text"].startswith("攻击") and "NBattleMain" in wins(b):     # a gather task opens a march too
            went = send_march(b)
            log(f"radar: {act['text'].split(' ')[0]} march {'sent' if went else 'not sent'}")
            sent += went
            if not went:
                close_popups(b)
        elif act["text"].startswith("攻击"):
            dep = find(b, "win", text="一键上阵")
            if dep:
                press(b, dep, wait=0.6)
            guard_heroes(b)
            go = find(b, "win", text="出征")
            if go and safe(go):
                press(b, go, wait=1.0)
                if march_refused(b):
                    close_popups(b)
                    break
                sent += 1
                log("radar: attack sent")
            else:
                log("radar: no 出征 (march queue full?)")
        else:
            sent += 1
            log(f"radar: {act['text'].split(' ')[0]} sent")
        if not open_radar(b):
            break
    _radar_waiting = waiting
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


DROID_JS = """(() => {
  // seconds since the game's daily reset (the droid comes 10 min after it, every third day, for 30 min)
  let D = null; for (const n of ['GameData', 'DataCenter', 'DATA']) { try { const x = __require(n); if (x.DATA) { D = x.DATA; break; } } catch (e) {} }
  return D ? D.getLocalTime() - D.UserData._systemZeroTime : null;
})()"""


def droid_time(b):
    """Every day from the reset to the droid's end (DROID_JS): the 联盟机甲 hours."""
    t = b.p.call("Runtime.evaluate", expression=DROID_JS, returnByValue=True)["result"].get("value")
    return t is not None and 0 <= t <= 2400
