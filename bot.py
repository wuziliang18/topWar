"""Top War auto bot over CDP (no real mouse). Each round claims rewards and queues troops; building and merging
run from the page's 建筑工具 menu. Everything is read from the game's scene (scene.py, tools.py), not from pictures."""
import hashlib, json, os, time, logging
from cdp import Page

D = os.path.dirname(os.path.abspath(__file__))
logging.basicConfig(filename=os.path.join(D, "bot.log"), level=logging.INFO,
                    format="%(asctime)s %(message)s", datefmt="%m-%d %H:%M:%S")
log = logging.info


def notify(msg, title):
    """Mac notification. json.dumps quotes the AppleScript for the shell; "$" is dropped so the shell expands nothing."""
    os.system("osascript -e %s >/dev/null 2>&1 &" % json.dumps(
        f'display notification "{msg}" with title "{title}"', ensure_ascii=False).replace("$", ""))


def on_map(x, y):
    """Point is on the playfield, not under the HUD."""
    if y < 160 and x < 320 or y < 90 or y > 805:
        return False
    if 560 < x < 1040 and y > 670:  # bottom bar + task strip
        return False
    return x < 1500


PAUSE = os.path.join(D, "PAUSE")


class Paused(Exception):
    pass


class JobRequested(Exception):
    pass


class StepTimeout(Exception):
    pass


PAGE_W, PAGE_H = 1600, 829
DIAMOND_JS = """(() => { const n = cc.find('UICanvas/MainUIWrapper');
  const l = n && n.getComponentsInChildren(cc.Label).find(l => l.node.parent && l.node.parent.name === 'DiamondNode'
    && l.node.activeInHierarchy);
  return l ? l.string.replace(/,/g, '') : null; })()"""
CYCLE_REST = 600        # seconds between two rounds; the page's 立即执行全流程 starts one at once
REST_GATHER_EVERY = 30      # seconds between looks for a gather team home, between rounds
LIB_GATHER_EVERY = 120     # a 资料库 open, none of ours on it and its team not out: rest_gather runs gather this often
MY_MARCHES_JS = """(() => { try { return Object.keys(__require('NWorldMapMarchModel').default.instance.myMarch || {}); }
  catch (e) { return null; } })()"""
STEP_SECONDS = 180      # one step may not run longer than this
STUCK_RELOAD = 2        # rounds in a row that cannot get back to base before the game page is reloaded
GAME_LOAD_SECONDS = 120

# names of "act:kind" jobs, shown in the page (BUTTON_JS) and in the notification when a job ends
JOB_ACT_NAMES = {"merge": "合并", "merge2": "合并两次", "train": "全部生产", "one": "造兵", "fill": "补齐",
                 "clean": "合并整理", "expand": "扩建",
                 "hunt5": "连续打野", "rally5": "连续战锤"}
JOB_KIND_NAMES = {"all": "全部兵种", "island": "全岛", "黑暗陆军": "陆军", "黑暗海军": "海军", "黑暗空军": "空军"}


def job_label(job):
    act, _, kind = job.partition(":")
    return JOB_ACT_NAMES.get(act, act) + JOB_KIND_NAMES.get(kind, kind)


# 设置 panel switches: (key, text, default); Bot.on reads them
CFG_SWITCHES = [("donate", "联盟捐金币", True),
                ("gather", "自动采集", True), ("coin_box", "开金币砰砰宝箱", False),
                ("prune", "删除配不上对的兵和建筑", False)]
# 设置 panel rows: (key, text, default, min, max); tools.setting reads the values the page stores under these keys
CFG_ROWS = [("金矿", "金矿最少", 10, 1, 99), ("兵工厂", "兵工厂最高级最少", 4, 1, 99), ("造船厂", "造船厂最高级最少", 4, 1, 99),
            ("飞机厂", "飞机厂最高级最少", 4, 1, 99)]
# Pause button shown in the page header of the bot Chrome. It only flips localStorage.twbot_pause;
# the bot reads that flag before every click. __twbotBeat is the bot's heartbeat for the label.
BUTTON_JS = r"""
(() => {
  if (window.__twbotBtnVer === '__BUTTON_VER__') return;
  if (window.__twbotBtn) window.__twbotBtn.remove();     // an older version of these buttons
  document.querySelectorAll('[data-twbot-jobs]').forEach(e => e.remove());   // every older copy of the job buttons
  const b = document.createElement('button');
  window.__twbotBtn = b;
  window.__twbotBtnVer = '__BUTTON_VER__';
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
  menu.dataset.twbotDrop = '1';     // cdp.Page hides it before a click of the bot's
  menu.style.cssText = 'display:none;position:absolute;top:34px;left:0;background:#fff;border-radius:10px;' +
    'box-shadow:0 4px 16px rgba(0,0,0,.25);padding:8px;flex-direction:column;gap:6px';
  menuBtn.onclick = () => { menu.style.display = menu.style.display === 'none' ? 'flex' : 'none'; };
  const wrap = document.createElement('div');
  wrap.style.cssText = 'position:relative';
  wrap.appendChild(menuBtn); wrap.appendChild(menu); jobs.appendChild(wrap);
  const NAMES = __JOB_ACT_NAMES__, KIND_NAMES = __JOB_KIND_NAMES__;
  for (const [kind, acts] of [['金矿', 'm'], ['兵工厂', 'mof'], ['造船厂', 'mof'], ['飞机厂', 'mof'], ['战车', 'm'], ['船', 'm'], ['飞机', 'm'], ['all', 'mct'], ['island', 'e'], ['黑暗陆军', 'h'], ['黑暗海军', 'h'], ['黑暗空军', 'h'], ['战锤', 'r']]) {
    const row = document.createElement('div');
    row.style.cssText = 'display:flex;gap:6px;align-items:center';
    const name = document.createElement('span');
    name.textContent = KIND_NAMES[kind] || kind;
    name.style.cssText = 'font:bold 13px sans-serif;color:#333;width:48px';
    row.appendChild(name);
    for (const act of ['merge', 'one', 'fill', 'clean', 'train', 'expand', 'hunt5', 'rally5']) {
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
  // 岛屿透视: what each island of the current 岛屿大作战 layer holds. The server sends every island's content with
  // the layer (UserData.IsleData); only 未知岛屿 is rolled when stepped on. Reads data, clicks nothing.
  const isleOut = document.createElement('div');
  isleOut.style.cssText = 'display:none;font:13px sans-serif;color:#333;line-height:1.6';
  const isleRead = () => {
    const D = __require('DataCenter').DATA.UserData.IsleData;
    if (!D || !D.DataInited) return '先打开一次岛屿大作战';
    const c = D.getCurrentChapter();
    if (!c) return '没有进行中的岛屿';
    const T = __require('TableManager').TABLE, L = __require('LocalManager').LOCAL;
    const TN = __require('TableName').TableName, G = __require('GameTools').default;
    const done = new Set(c.PathList.map(p => p.StageId + '/' + p.Pos));
    const what = f => {
      const r = f.Data;
      if (!r) return '?';
      if (r.type === 1 || r.type === 11)
        return (r.type === 11 ? 'BOSS ' : '怪 ') + L.getText(r.name) + ' 战力 ' + G.GetLargeNumberShow(f.getFlagPower());
      if (r.type === 3) {
        const b = T.getTableDataById(TN.EFFECTBUFF, String(r.para1));
        return '增益 ' + (b ? L.getText(b.string) + ' +' + G.getBuffValueShow(r.para2, b.value_type) : r.para1);
      }
      return { 2: '宝藏', 4: '要塞（回血）', 5: '<b style="color:#c0392b">未知岛屿（踩了才抽）</b>', 6: '陷阱', 7: '机油' }[r.type] || '类型 ' + r.type;
    };
    const hp = D.HpMax ? Math.round(D.HpCurr * 100 / D.HpMax) : 0;
    return '<b>第 ' + (c.ChapterId - 10) + ' 层，血量 ' + hp + '%</b>（第 1 排在最下面，每排从左到右）<br>' +
      c.StageList.map(st => (st.StageId === D.CurrStage ? '▶ ' : '') + '第 ' + (st.StageIndex + 1) + ' 排：' +
        st.FlagList.map(f => what(f) + (done.has(st.StageId + '/' + f.Pos) ? '（走过）' : '')).join('　|　')).join('<br>');
  };
  const isleRow = document.createElement('div');
  isleRow.style.cssText = 'display:flex;gap:6px;align-items:center';
  const isleName = document.createElement('span');
  isleName.textContent = '岛屿';
  isleName.style.cssText = 'font:bold 13px sans-serif;color:#333;width:48px';
  const isleBtn = document.createElement('button');
  isleBtn.textContent = '透视';
  isleBtn.style.cssText = 'padding:5px 10px;border:0;border-radius:12px;font:bold 13px sans-serif;color:#fff;' +
    'cursor:pointer;white-space:nowrap;background:#2e9e6b';
  isleBtn.onclick = () => {
    try { isleOut.innerHTML = isleRead(); } catch (e) { isleOut.textContent = '读不到岛屿数据：' + e; }
    isleOut.style.display = 'block';
  };
  isleRow.appendChild(isleName); isleRow.appendChild(isleBtn);
  menu.appendChild(isleRow); menu.appendChild(isleOut);
  // 设置: the cycle's options, kept in localStorage.twbot_cfg as JSON; the bot reads them every heartbeat and
  // tools.setting checks the numbers
  const cfgOf = () => { try { return JSON.parse(localStorage.twbot_cfg || '{}'); } catch (e) { return {}; } };
  const setBtn = document.createElement('button');
  setBtn.textContent = '设置 ▾';
  setBtn.style.cssText = 'padding:6px 12px;border:0;border-radius:14px;font:bold 13px sans-serif;color:#fff;' +
    'cursor:pointer;background:#5b6b7f';
  const panel = document.createElement('div');
  panel.dataset.twbotDrop = '1';
  panel.style.cssText = 'display:none;position:absolute;top:34px;left:0;background:#fff;border-radius:10px;' +
    'box-shadow:0 4px 16px rgba(0,0,0,.25);padding:10px;flex-direction:column;gap:8px;font:bold 13px sans-serif;' +
    'color:#333;white-space:nowrap';
  // each input reads the stored value again when the panel opens: the bot or a script may have changed it since
  const refresh = [];
  setBtn.onclick = () => {
    const open = panel.style.display === 'none';
    if (open) refresh.forEach(f => f());
    panel.style.display = open ? 'flex' : 'none';
  };
  const save = (k, v) => { const c = cfgOf(); c[k] = v; localStorage.twbot_cfg = JSON.stringify(c); };
  for (const [k, text, def] of __CFG_SWITCHES__) {
    const row = document.createElement('label');
    const box = document.createElement('input');
    box.type = 'checkbox';
    refresh.push(() => { box.checked = cfgOf()[k] ?? def; });
    box.onchange = () => save(k, box.checked);
    row.appendChild(box); row.appendChild(document.createTextNode(' ' + text));
    panel.appendChild(row);
  }
  for (const [k, text, def, min, max] of __CFG_ROWS__) {
    const row = document.createElement('label');
    row.style.cssText = 'display:flex;gap:6px;align-items:center;justify-content:space-between';
    const n = document.createElement('input');
    n.type = 'number'; n.min = min; n.max = max; n.style.cssText = 'width:52px';
    refresh.push(() => { n.value = cfgOf()[k] ?? def; });
    n.onchange = () => { const v = parseInt(n.value, 10); if (v >= min && v <= max) save(k, v); else n.value = cfgOf()[k] ?? def; };
    row.appendChild(document.createTextNode(text)); row.appendChild(n);
    panel.appendChild(row);
  }
  const setWrap = document.createElement('div');
  setWrap.style.cssText = 'position:relative';
  setWrap.appendChild(setBtn); setWrap.appendChild(panel); jobs.appendChild(setWrap);
  // 部件: parts.js's plan (what each 军火库 slot lacks, in 3级 parts); read on open, shows only.
  const partBtn = document.createElement('button');
  partBtn.textContent = '部件 ▾';
  partBtn.style.cssText = setBtn.style.cssText;
  const partPanel = document.createElement('div');
  partPanel.dataset.twbotDrop = '1';
  partPanel.style.cssText = panel.style.cssText + ';font-weight:normal';
  const paintParts = () => {
    try {
      const { ore, boxes, stones, can3, rows, todo } = __PARTS_PLAN_JS__;
      const cell = 'padding:2px 8px;border-bottom:1px solid #eee';
      let h = '<b>材料</b><div>矿石残渣 ' + ore + '，可造 1 级宝箱 ' + boxes + ' 个</div><div>' +
        stones.map(s => s[0] + ' ' + s[1]).join('、') + '，可造 3 级件 ' + can3 + ' 个</div>';
      h += '<b style="margin-top:6px">先造</b>' + (todo.length ? '<div>' + todo.slice(0, 3).map((r, i) => (i + 1) + '. ' + r.name +
        '（' + r.army + '槽' + r.pos + ' ' + r.lv + '→' + (r.lv + 1) + '，差 ' + r.lack + ' 个 3 级）').join('<br>') + '</div>' : '<div>无</div>');
      h += '<table style="border-collapse:collapse;margin-top:6px"><tr><th style="' + cell + '">兵种</th><th style="' + cell +
        '">槽</th><th style="' + cell + '">部件</th><th style="' + cell + '">差 3 级件</th></tr>' + rows.map(r =>
        '<tr><td style="' + cell + '">' + r.army + '</td><td style="' + cell + '">' + r.pos + '</td><td style="' + cell + '">' +
        r.name + (r.lv ? ' ' + r.lv + ' 级' : '') + '</td><td style="' + cell + '">' +
        (r.lack === null ? '-' : r.lack === 0 ? '可升' : r.lack) + '</td></tr>').join('') + '</table>';
      partPanel.innerHTML = h;
    } catch (e) { partPanel.textContent = '读不到部件数据：' + e; }
  };
  partBtn.onclick = () => {
    const open = partPanel.style.display === 'none';
    if (open) paintParts();
    partPanel.style.display = open ? 'flex' : 'none';
  };
  const partWrap = document.createElement('div');
  partWrap.style.cssText = 'position:relative';
  partWrap.appendChild(partBtn); partWrap.appendChild(partPanel); jobs.appendChild(partWrap);
  // 图纸: blueprint.js's plan (each building tech's next level: 图纸 and gold against the stock); read on open.
  const bpBtn = document.createElement('button');
  bpBtn.textContent = '图纸 ▾';
  bpBtn.style.cssText = setBtn.style.cssText;
  const bpPanel = document.createElement('div');
  bpPanel.dataset.twbotDrop = '1';
  bpPanel.style.cssText = panel.style.cssText + ';font-weight:normal';
  const paintBp = () => {
    try {
      const { coin, rows } = __BLUEPRINT_PLAN_JS__;
      const cell = 'padding:2px 8px;border-bottom:1px solid #eee';
      const th = t => '<th style="' + cell + '">' + t + '</th>', td = t => '<td style="' + cell + '">' + t + '</td>';
      bpPanel.innerHTML = '<div>持有金币 ' + coin + '</div><table style="border-collapse:collapse;margin-top:6px"><tr>' +
        th('科技') + th('等级') + th('图纸 需要/持有') + th('金币') + th('前置') + '</tr>' + rows.map(r => r.max
          ? '<tr>' + td(r.name) + td(r.lv) + td('满级') + td('') + td('') + '</tr>'
          : '<tr>' + td(r.name) + td(r.lv + '→' + (r.lv + 1)) +
            td(r.need + ' / ' + r.have + (r.run ? '，够 ' + r.run + ' 级' : '，差 ' + (r.need - r.have))) +
            td(r.cost + (r.coinOk ? '' : '，不够')) + td(r.wait.length ? '先升 ' + r.wait.join('、') : '无') + '</tr>').join('') +
        '</table>';
    } catch (e) { bpPanel.textContent = '读不到图纸数据：' + e; }
  };
  bpBtn.onclick = () => {
    const open = bpPanel.style.display === 'none';
    if (open) paintBp();
    bpPanel.style.display = open ? 'flex' : 'none';
  };
  const bpWrap = document.createElement('div');
  bpWrap.style.cssText = 'position:relative';
  bpWrap.appendChild(bpBtn); bpWrap.appendChild(bpPanel); jobs.appendChild(bpWrap);
  // the gold the 金矿 make a minute, the game's own figure (UserData.getPerSecondCoin), in the HUD's units
  const coin = document.createElement('span');
  coin.style.cssText = 'font:bold 13px sans-serif;color:#b8860b;margin-left:6px';
  const paintCoin = () => {
    try {
      const U = __require('DataCenter').DATA.UserData, G = __require('GameTools');
      coin.textContent = '金币 +' + (G.default || G).GetLargeNumberShow(U.getPerSecondCoin() * 60) + '/分钟';
    } catch (e) { coin.textContent = ''; }
  };
  paintCoin(); setInterval(paintCoin, 10000);
  jobs.appendChild(coin);
  jobs.appendChild(status);
  // a red 停止 button while a job runs; a green banner for a few seconds when one ends (no alert(): it would
  // block the page and the bot with it)
  const stop = document.createElement('button');
  stop.textContent = '停止';
  stop.style.cssText = 'display:none;padding:6px 12px;border:0;border-radius:14px;font:bold 13px sans-serif;' +
    'color:#fff;cursor:pointer;background:#d33';
  stop.onclick = () => { localStorage.twbot_job_stop = '1'; stop.textContent = '停止中…'; };
  // 暂停 holds the running job at its next tap; 继续 lets it go on from there
  const hold = document.createElement('button');
  hold.style.cssText = 'display:none;padding:6px 12px;border:0;border-radius:14px;font:bold 13px sans-serif;' +
    'color:#fff;cursor:pointer;background:#d9822b';
  hold.onclick = () => { localStorage.twbot_job_pause = localStorage.twbot_job_pause === '1' ? '0' : '1'; paintJob(); };
  jobs.appendChild(hold);
  jobs.appendChild(stop);
  // 全流程: when the next round starts (window.__twbotNext from the bot), and a button that runs every step now,
  // their own timers (hourly 扩建, half-hourly 采集 ...) reset
  const next = document.createElement('span');
  next.style.cssText = 'font:bold 13px sans-serif;color:#333;margin-left:4px';
  const full = document.createElement('button');
  full.textContent = '立即执行全流程';
  full.style.cssText = 'padding:6px 12px;border:0;border-radius:14px;font:bold 13px sans-serif;color:#fff;' +
    'cursor:pointer;background:#7a4fd8';
  full.onclick = () => { localStorage.twbot_full = '1'; paintNext(); };
  const paintNext = () => {
    const n = window.__twbotNext, alive = Date.now() - (window.__twbotBeat || 0) < 300000;
    full.textContent = localStorage.twbot_full === '1' ? '全流程排队中…' : '立即执行全流程';
    // paused, or a 建筑工具 job queued or running (the round starts over right after it): no countdown holds
    const held = localStorage.twbot_pause === '1' || window.__twbotFilePause || window.__twbotJobNow || localStorage.twbot_job;
    if (!alive || !n || held) { next.textContent = ''; return; }
    if (n.running) { next.textContent = n.full ? '全流程执行中' : '本轮执行中'; return; }
    const s = Math.max(0, Math.round((n.at - Date.now()) / 1000));
    next.textContent = '下一轮 ' + String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
  };
  jobs.insertBefore(full, jobs.firstChild);
  jobs.insertBefore(next, full.nextSibling);
  setInterval(paintNext, 1000);
  const label = j => { const [a, k] = j.split(':'); return (NAMES[a] || a) + (KIND_NAMES[k] || k); };
  const paintJob = () => {
    const now = window.__twbotJobNow, queued = localStorage.twbot_job, done = window.__twbotJobDone;
    stop.style.display = now ? '' : 'none';
    if (!now) stop.textContent = '停止';
    hold.style.display = now ? '' : 'none';
    hold.textContent = localStorage.twbot_job_pause === '1' ? '已暂停 · 继续' : '暂停';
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
    .replace("__JOB_KIND_NAMES__", json.dumps(JOB_KIND_NAMES, ensure_ascii=False)) \
    .replace("__CFG_ROWS__", json.dumps(CFG_ROWS, ensure_ascii=False)) \
    .replace("__CFG_SWITCHES__", json.dumps(CFG_SWITCHES, ensure_ascii=False)) \
    .replace("__PARTS_PLAN_JS__", open(os.path.join(D, "parts.js")).read()) \
    .replace("__BLUEPRINT_PLAN_JS__", open(os.path.join(D, "blueprint.js")).read())
# an open page keeps its buttons until BUTTON_JS changes: the version is the script's hash, so a bot restart with
# a changed menu replaces them without a page reload
BUTTON_VER = hashlib.sha1(BUTTON_JS.encode()).hexdigest()[:12]
BUTTON_JS = BUTTON_JS.replace("__BUTTON_VER__", BUTTON_VER)


class Bot:
    spent = 0       # diamonds the running step spent as the player allowed (寻宝行会, 连续打野's and 连续战锤's 体力), see watch_diamonds

    def __init__(self):
        self.p = Page()
        self.full_now = False                 # 立即执行全流程 clicked in the page
        self.job, self.job_stop = "", False   # job requested from the page buttons, see run_job
        self.install_button()
        self.deadline = None
        self.step_times = []                  # run_step appends; a Bot made between rounds runs one before any cycle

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
            "(window.__twbotBtnVer === %s || eval(%s), window.__twbotBeat = Date.now(), window.__twbotFilePause = %s,"
            " [localStorage.twbot_pause === '1', localStorage.twbot_resume || '', localStorage.twbot_job || '',"
            "  localStorage.twbot_job_stop === '1', innerWidth, localStorage.twbot_cfg || '', localStorage.twbot_full === '1',"
            "  localStorage.twbot_job_pause === '1'])"
            % (json.dumps(BUTTON_VER), json.dumps(BUTTON_JS), "true" if os.path.exists(PAUSE) else "false")))
        paused, resume, self.job, self.job_stop, width, cfg, self.full_now, self.job_pause = \
            r.get("result", {}).get("value") or [False, "", "", False, PAGE_W, "", False, False]
        try:
            self.cfg = json.loads(cfg) if cfg else {}
        except ValueError:
            self.cfg = {}
        if width != PAGE_W:             # another DevTools client dropped our size override: put it back
            self.fix_viewport()
        if resume and resume != getattr(self, "_resume_seen", resume):
            if os.path.exists(PAUSE):
                os.remove(PAUSE)
                log("resumed from the page button")
        self._resume_seen = resume
        return bool(paused)

    def rest_rally(self):
        """Between rounds: a 战锤 rally bubble on the home island is joined at once (a rally lasts a few minutes, the
        rest ten). Only reads the screen otherwise; on the world map or with a window open it is left to the round."""
        import scene
        s = scene.read(self)
        if scene.on_home_island(s) and scene.join_rally(self, [i for i in s["buttons"] if i["on"]]):
            scene.close_popups(self)

    def rest_gather(self):
        """Between rounds, every REST_GATHER_EVERY: a gather team (大郎, 粮食队) whose march is no longer out is sent
        again at once (gather), not at the next round (the player: a team home waits for nothing). Marches and queues
        read from the game's data, so the home island stays as it is while gather would send no team (自动采集 off, a
        radar task waiting, no queue free, the queue cap, FOOD_QUEUES). An open 资料库 none of ours is on runs gather
        every LIB_GATHER_EVERY with FOOD_QUEUES queues or more, free or not, radar task or not, unless the team
        library_team picks is out (it is left alone while it gathers): gather frees a queue for it (library_first)."""
        import scene
        if time.time() - getattr(self, "_rest_gather_last", 0) < REST_GATHER_EVERY:
            return
        self._rest_gather_last = time.time()
        if not self.on("gather"):
            return
        out = self.p.call("Runtime.evaluate", expression=MY_MARCHES_JS, returnByValue=True)["result"].get("value")
        q = self.p.call("Runtime.evaluate", expression=scene.MARCH_DATA_JS, returnByValue=True)["result"].get("value")
        lib = self.p.call("Runtime.evaluate", expression=scene.LIBRARY_JS, returnByValue=True)["result"].get("value")
        team = lib and not lib[2] and q and q[1] >= scene.FOOD_QUEUES and scene.library_team(self)
        if team and (out is None or scene.team_ids().get(team) not in out):    # an open 资料库 first: gather recalls for it
            if time.time() - getattr(self, "_lib_gather_last", 0) >= LIB_GATHER_EVERY:
                self._lib_gather_last = time.time()
                self.run_step("rest gather", lambda: scene.gather(self))
                scene.close_popups(self)
            return
        if scene._radar_waiting or out is None or not q or q[0] >= q[1]:
            return
        ids = scene.team_ids()
        if sum(ids.get(t) in out for t in scene.CAPPED_TEAMS) >= q[1] - 1:    # one queue stays for 主力, as in gather
            return
        if not any(ids.get(t) not in out and time.time() >= scene._gather_until.get(t, 0)
                   and (t == "dalang" or q[1] >= scene.FOOD_QUEUES) for t in scene.CAPPED_TEAMS):
            return
        self.run_step("rest gather", lambda: scene.gather(self))
        scene.close_popups(self)

    def check(self):
        paused = self.browser_paused()
        if getattr(self, "in_job", False):
            if self.job_stop:               # the red 停止 button next to the job buttons
                raise Paused()
            if self.job_pause:              # the job's own 暂停: a job runs whether the cycle is paused or not
                self.hold("job")
            return
        if self.job:
            raise JobRequested()
        if os.path.exists(PAUSE):           # ./tw pause or a diamond drop: the round stops
            raise Paused()
        if paused:                          # the page's pause button: the step waits where it is
            self.hold("step")

    def hold(self, what):
        """Wait at this tap while the page holds it (a job's 暂停, or the pause button for a round's step), then go on
        from here; a step's deadline moves by the time held. 停止 (job) or a job request, ./tw pause (step) end it."""
        log(f"{what} held from the page")
        t0 = time.time()
        while True:
            time.sleep(2)
            paused = self.browser_paused()
            page_alive()            # held, not stuck: stall_watch leaves it
            if what == "job":
                if self.job_stop:
                    raise Paused()
                if not self.job_pause:
                    break
            else:
                if self.job:
                    raise JobRequested()
                if os.path.exists(PAUSE):
                    raise Paused()
                if not paused:
                    break
        if self.deadline:
            self.deadline += time.time() - t0
        log(f"{what} resumed after {round(time.time() - t0)}s")

    def run_job(self):
        """A job from the page buttons. It runs even while the cycle is paused and leaves the pause state as it was."""
        import tools
        job = self.job
        js = lambda e: self.p.call("Runtime.evaluate", expression=e, returnByValue=True)
        js("localStorage.removeItem('twbot_job'); localStorage.removeItem('twbot_job_stop'); localStorage.removeItem('twbot_job_pause');"
           " window.__twbotJobNow = %s" % json.dumps(job))
        self.in_job, self.job = True, ""
        self.deadline = None
        result, note = "完成", None
        try:
            note = tools.run(self, job)
        except Paused:
            log(f"tools: {job} stopped from the page")
            result = "已停止"
        except Exception as e:
            log(f"tools: {job} failed: {e!r}")
            result = "出错"
        finally:
            self.in_job = False
            if isinstance(note, str):
                result += f"，{note}"
            msg = f"{result}：{job_label(job)}"
            js("window.__twbotJobNow = ''; localStorage.removeItem('twbot_job_stop'); localStorage.removeItem('twbot_job_pause');"
               " window.__twbotJobDone = {t: Date.now(), ok: %s, result: %s, job: %s}"
               % ("true" if result.startswith("完成") else "false", json.dumps(result), json.dumps(job)))
            notify(msg, "Top War 建筑工具")

    def click(self, x, y, wait=1.0):
        self.check()
        if self.deadline and time.time() > self.deadline:
            raise StepTimeout(f"step ran over {STEP_SECONDS}s")
        self.p.click(x, y)
        time.sleep(wait)

    # windows and the world map are read from the game's scene, see scene.py
    def close_popups(self):
        import scene
        return scene.close_popups(self)

    def diamonds(self):
        """The HUD's diamond count, or None when it is not on screen."""
        v = self.p.call("Runtime.evaluate", returnByValue=True, expression=DIAMOND_JS)["result"].get("value")
        return int(v) if v and v.isdigit() else None

    def watch_diamonds(self, name, before):
        """Diamonds are spent only where the player allowed it (寻宝行会, 连续打野's and 连续战锤's 体力, counted in self.spent): a step that lowered
        them by more pauses the bot for a person to look."""
        after = self.diamonds()
        spent, self.spent = self.spent, 0
        if before is not None and after is not None and after < before - spent:
            log(f"ERROR diamonds dropped during {name}: {before} -> {after}; pausing")
            open(PAUSE, "w").close()

    def run_step(self, name, fn, seconds=STEP_SECONDS):
        self.deadline = time.time() + seconds
        gems = self.diamonds()
        t0 = time.time()
        try:
            fn()
        except StepTimeout as e:
            log(f"ERROR step {name}: {e}; skipping to next step")
            self.deadline = None
            try:
                self.close_popups()
            except StepTimeout:
                pass
        finally:
            self.deadline = None
            self.watch_diamonds(name, gems)
            self.step_times.append((name, round(time.time() - t0)))

    def on(self, key):
        """A 设置 switch: the page's value, else its default (CFG_SWITCHES). A number counts too: gather was the
        number row 采集队数 before, and a count stored then still reads as on, 0 as off (the page's checkbox agrees)."""
        v = getattr(self, "cfg", {}).get(key)
        return bool(v) if isinstance(v, int) else next(d for k, _, d in CFG_SWITCHES if k == key)

    def cycle(self):
        import scene, tools
        if not scene.close_popups(self):
            self.stuck = getattr(self, "stuck", 0) + 1
            if self.stuck < STUCK_RELOAD or not self.reload_game():
                return
        self.stuck = 0
        self.step_times, t0 = [], time.time()
        # 智能训练 first: its 2 minutes are spent at once, not after a long round (the player)
        self.run_step("smart train", lambda: tools.smart_train(self), seconds=600)   # 2 min of taps, then one unit per capped factory
        # first thing after a start, then hourly
        self.run_step("expand", self.expand, seconds=tools.EXPAND_BUDGET + STEP_SECONDS)
        for name, fn in (("collect", scene.collect), ("tasks", scene.claim_tasks), ("bounty", scene.bounty), ("rally", scene.auto_rally), ("radar", scene.radar), ("tower", scene.launch_tower), ("gather", scene.gather), ("castle cos", scene.castle_cos), ("hammer", scene.hammer), ("truck", scene.truck), ("deep sea", scene.deep_sea), ("treasure", scene.treasure_shop), ("mine", scene.mine_cave), ("adventure", scene.adventure),
                         ("red dots", scene.red_dot_sweep), ("hero recruit", scene.hero_recruit), ("hero upstar", scene.hero_upstar), ("talent", scene.talent), ("formation", scene.formation), ("counter", scene.counter_study),
                         ("alliance", scene.alliance), ("chat reward", scene.chat_reward), ("ruin item", scene.ruin_item), ("donate", scene.alliance_donate), ("build donate", scene.alliance_build_donate), ("mecha donate", scene.mecha_free_donate), ("mail", scene.mail),
                         ("parts", scene.make_parts), ("element", scene.element_up),
                         ("bag", scene.use_bag_items),      # after alliance gifts and mail and the parts made, which fill the bag
                         ("strengthen", scene.strengthen),  # after the bag merged parts
                         ("merge", lambda b: b.merge_all()), ("hq tech", scene.hq_tech), ("hero skills", scene.hero_skills), ("card", scene.card_watch),
                         ("airdrop", scene.secret_airdrop)):
            self.run_step(name, lambda f=fn: f(self), seconds=STEP_SECONDS + {"merge": tools.MERGE_REFILL_BUDGET, "tower": scene.TOWER_RECALL_WAIT}.get(name, 0))
        slow = ", ".join(f"{n} {t}s" for n, t in self.step_times if t >= 3)
        log(f"round: {round(time.time() - t0)}s ({slow})")

    def reload_game(self):
        """A window close_popups cannot shut (CSMainUIPanel held the bot from 03:59 to 08:05 one night): reload the
        game page and wait for the home island. True when the round can go on."""
        import scene
        log(f"recover: not at base {self.stuck} rounds in a row, reloading the game")
        self.stuck = 0
        self.p.call("Page.reload")
        end = time.time() + GAME_LOAD_SECONDS
        while time.time() < end:
            time.sleep(5)
            try:
                if scene.on_home_island(scene.read(self)):
                    break
            except Exception:       # the page is still loading: no cc yet
                pass
        ok = scene.close_popups(self)
        log(f"recover: game reloaded, {'at base' if ok else 'still not at base'}")
        return ok

    def show_next(self, at=None, full=False):
        """The page's 下一轮 countdown: at is when the next round starts; None while one runs."""
        v = {"running": True, "full": full} if at is None else {"at": int(at * 1000)}
        self.p.call("Runtime.evaluate", expression=f"window.__twbotNext = {json.dumps(v)}")

    def start_full(self):
        """立即执行全流程 from the page: every step's own timer starts over, so this round runs them all."""
        import scene
        for k in [k for k in vars(scene) if k.startswith("_") and k.endswith(("_last", "_until"))]:
            v = getattr(scene, k)
            v.clear() if isinstance(v, dict) else setattr(scene, k, 0.0)    # _store_last is per store
        self._expand_last = self._merge_last = 0
        self.p.call("Runtime.evaluate", expression="localStorage.removeItem('twbot_full')")
        self.full_now = False
        log("full run requested from the page")

    def merge_all(self):
        """一键合并 every 10 minutes: building pairs up to the tech cap (factories built back to their minimum), troops
        in their stores."""
        import tools
        if time.time() - getattr(self, "_merge_last", 0) < 600:
            return
        self._merge_last = time.time()
        tools.merge_all(self)

    def expand(self):
        """At most once an hour: building takes minutes and the room changes slowly."""
        import tools
        if time.time() - getattr(self, "_expand_last", 0) < 3600:
            return
        self._expand_last = time.time()
        tools.expand(self)


DEAD_PAGE = 180     # seconds of no answer from the game page (hung, crashed, Chrome closed) before Chrome restarts
_dead_since = None


def restart_chrome():
    """Chrome (this bot's profile only) is killed and started again by ./tw chrome, which waits for the game to load."""
    import subprocess
    subprocess.run(["pkill", "-f", "--", f"--user-data-dir={D}/chrome-profile"])
    time.sleep(5)
    subprocess.run([os.path.join(D, "tw"), "chrome"])


def page_failed():
    """The page did not answer: after DEAD_PAGE of that, Chrome restarts; the pause switch lives in the page's
    localStorage and stays as it was."""
    global _dead_since
    now = time.time()
    if _dead_since is None:
        _dead_since = now
    elif now - _dead_since >= DEAD_PAGE:
        log(f"page dead for {int(now - _dead_since)}s, restarting Chrome")
        restart_chrome()
        _dead_since = None


def page_alive():
    global _dead_since, _beat
    _dead_since = None
    _beat = time.time()


STALL = 1800        # seconds with neither a log line nor a loop pass: the process is stuck, Chrome and the bot restart
_beat = time.time()


def stall_watch():
    """A thread: when the main loop hangs (a call that never returns) nothing else notices. With no log line and no
    loop pass (paused ones count) for STALL, Chrome is restarted and this process replaces itself with a fresh one."""
    import sys
    log_file = os.path.join(D, "bot.log")
    while True:
        time.sleep(60)
        last = max(_beat, os.path.getmtime(log_file) if os.path.exists(log_file) else 0)
        if time.time() - last < STALL:
            continue
        log(f"no log and no loop pass for {int(time.time() - last)}s, restarting Chrome and the bot")
        restart_chrome()
        os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), *sys.argv[1:]])


if __name__ == "__main__":
    import sys
    once = "--once" in sys.argv
    if not once:
        import threading
        threading.Thread(target=stall_watch, daemon=True).start()
    bot = None
    while True:
        try:
            bot = bot or Bot()
            paused = bot.browser_paused() or os.path.exists(PAUSE)
            page_alive()
            if bot.job:
                bot.run_job()
                continue
            if paused:
                time.sleep(3)
                continue
            full = bot.full_now
            if full:
                bot.start_full()
            bot.show_next(full=full)
            bot.cycle()
        except JobRequested:
            continue
        except Paused:
            log("paused")
            continue
        except Exception as e:
            log(f"error: {e!r}")
            bot = None              # reconnect next round (Chrome restarted, tab reloaded)
            page_failed()
            time.sleep(10)
        if once:
            break
        # rest between rounds; page buttons and pause still answer within a few seconds
        rest_until = time.time() + CYCLE_REST
        while time.time() < rest_until:
            time.sleep(3)
            try:
                bot = bot or Bot()      # after an error: reconnect here, so page jobs do not wait out the rest
                paused = bot.browser_paused() or os.path.exists(PAUSE)
                page_alive()
                bot.show_next(rest_until)
                if bot.job or bot.full_now:
                    break
                if not paused:
                    bot.rest_rally()
                    bot.rest_gather()
            except Paused:
                pass
            except JobRequested:
                break
            except Exception as e:
                log(f"rest error: {e!r}")
                bot = None
                page_failed()
