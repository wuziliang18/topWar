// Evaluated in the page: every visible, clickable button with its text, node path and CSS-pixel screen spot.
// Also the open windows. layer: the UICanvas layer it sits in (PopLayer/UILayer = an open window, MainUIWrapper = the HUD) or 'map'.
(() => {
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  // the node's own box in world space (getBoundingBoxToWorld also takes in every child)
  const box = n => {
    const a = n.convertToWorldSpaceAR(cc.v2(-n.anchorX * n.width, -n.anchorY * n.height));
    const b = n.convertToWorldSpaceAR(cc.v2((1 - n.anchorX) * n.width, (1 - n.anchorY) * n.height));
    return cc.rect(Math.min(a.x, b.x), Math.min(a.y, b.y), Math.abs(b.x - a.x), Math.abs(b.y - a.y));
  };
  // the middle of that box, not the anchor: tab toggles anchor at an edge and a click there misses
  const mid = n => {
    const b = box(n);
    return b.width > 0 && b.height > 0 ? cc.v2(b.x + b.width / 2, b.y + b.height / 2) : n.convertToWorldSpaceAR(cc.v2(0, 0));
  };
  const spot = n => {
    const cam = cc.Camera.findCamera(n);
    if (!cam) return null;
    const cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = mid(n);
    const k = cam.zoomRatio * r.height / d.height;
    return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)];
  };
  // a node scrolled out of a masked view (tab strips, lists) is drawn nowhere: a click there hits what is behind
  const clipped = n => {
    const w = mid(n);
    for (let p = n.parent; p; p = p.parent) {
      const m = p.getComponent(cc.Mask);
      if (m && m.enabledInHierarchy && !box(p).contains(w)) return true;
    }
    return false;
  };
  const texts = n => {
    const out = [];
    for (const l of n.getComponentsInChildren(cc.Label)) if (l.node.activeInHierarchy && l.string) out.push(l.string);
    for (const l of n.getComponentsInChildren(cc.RichText)) if (l.node.activeInHierarchy && l.string)
      out.push(l.string.replace(/<[^>]+>/g, ''));
    return out.join(' ').replace(/\s+/g, ' ').trim();
  };
  // a red dot is a visible sprite whose image is one of the img_hongdian* frames (node names vary per panel)
  const RED = /hongdian|reddot|red_?point/i;
  const red = n => n.children.some(function f(c) {
    if (!c.activeInHierarchy || c.opacity < 50) return false;
    const sp = c.getComponent(cc.Sprite);
    return !!(sp && sp.spriteFrame && RED.test(sp.spriteFrame.name)) || c.children.some(f);
  });
  // some cells draw the dot beside their button (作战指挥所's tech, 好礼连连看's medals): the parent holds it and no other button
  const redCell = n => red(n) || !!(n.parent && n.parent.getComponentsInChildren(cc.Button).length === 1 && red(n.parent));
  const layerOf = n => {
    let p = n;
    while (p.parent && p.parent.name !== 'UICanvas' && p.parent.name !== 'Canvas') p = p.parent;
    return p.parent && p.parent.name === 'Canvas' ? 'map' : p.name;
  };
  const path = n => { const a = []; for (let p = n; p && p.parent && a.length < 6; p = p.parent) a.unshift(p.name); return a.join('/'); };
  const u = cc.find('UICanvas'), wins = [];
  let topWin = null;      // the node of the last window in wins: its buttons carry top

  for (const l of ['UILayer', 'PopLayer', 'BattleLayer', 'UIAlert']) {
    const layer = u && u.getChildByName(l);
    if (!layer) continue;
    for (const w of layer.children) if (w.activeInHierarchy) {
      const c = w.getChildByName('CONTENT');
      wins.push(c ? (c.children.find(x => x.active) || w).name : w.name);
      topWin = w;
    }
  }
  // TipsLayer holds the passing tips, and also panels the game pushes over everything (AllianceInvitePanel, a
  // 邀请迁城 that takes every tap): those have a close button
  const tl = u && u.getChildByName('TipsLayer');
  if (tl) for (const w of tl.children)
    if (w.activeInHierarchy && w.getComponentsInChildren(cc.Button).some(b => /^btn_?close$/i.test(b.node.name))) { wins.push(w.name); topWin = w; }
  // the game's message boxes (确认使用… 取消/确定) sit in their own node under the scene, outside UICanvas
  const boxes = cc.director.getScene().children.filter(c => c !== u && c.name !== 'Canvas' && c.activeInHierarchy)
    .map(c => c.getComponentInChildren('MsgBoxComponent')).filter(m => m && m.node.activeInHierarchy).map(m => m.node);
  for (const m of boxes) { wins.push('MsgBox'); topWin = m; }
  const inTop = n => { for (let p = n; p; p = p.parent) if (p === topWin) return true; return false; };
  const out = [];
  for (const root of [u, cc.find('Canvas'), ...boxes]) {
    if (!root) continue;
    for (const b of root.getComponentsInChildren(cc.Button)) {
      const n = b.node;
      if (!n.activeInHierarchy || !b.interactable || !b.enabledInHierarchy) continue;
      const s = spot(n);
      if (!s) continue;
      const clip = clipped(n), on = s[0] >= r.left && s[0] <= r.right && s[1] >= r.top && s[1] <= r.bottom && !clip;   // off-screen map buttons too
      // checked: a tick box's or tab's state (cc.Toggle is a cc.Button), null for plain buttons
      out.push({name: n.name, text: texts(n), layer: boxes.includes(root) ? 'MsgBox' : layerOf(n), path: path(n), top: !!topWin && inTop(n), red: redCell(n), on, clip, x: s[0], y: s[1],
                checked: b instanceof cc.Toggle ? b.isChecked : null});
    }
  }
  // wins: open windows bottom to top, by their content panel's name (BagPanel, RadarTaskPrefab ...)
  return JSON.stringify({wins, world: !!((w => w && w.activeInHierarchy)(cc.find('UICanvas/WorldMapUIWrapper/NWorldMapUI'))), buttons: out});
})()
