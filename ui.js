// Evaluated in the page: every visible, clickable button with its text, node path and CSS-pixel screen spot.
// Also the open windows. layer: the UICanvas layer it sits in (PopLayer/UILayer = an open window, MainUIWrapper = the HUD) or 'map'.
(() => {
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const spot = n => {
    const cam = cc.Camera.findCamera(n);
    if (!cam) return null;
    const cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0)), w = n.convertToWorldSpaceAR(cc.v2(0, 0));
    const k = cam.zoomRatio * r.height / d.height;
    return [Math.round(r.left + r.width / 2 + (w.x - cw.x) * k), Math.round(r.top + r.height / 2 - (w.y - cw.y) * k)];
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
  const layerOf = n => {
    let p = n;
    while (p.parent && p.parent.name !== 'UICanvas' && p.parent.name !== 'Canvas') p = p.parent;
    return p.parent && p.parent.name === 'Canvas' ? 'map' : p.name;
  };
  const path = n => { const a = []; for (let p = n; p && p.parent && a.length < 6; p = p.parent) a.unshift(p.name); return a.join('/'); };
  const u = cc.find('UICanvas'), wins = [];
  for (const l of ['UILayer', 'PopLayer', 'BattleLayer', 'UIAlert']) {
    const layer = u && u.getChildByName(l);
    if (!layer) continue;
    for (const w of layer.children) if (w.activeInHierarchy) {
      const c = w.getChildByName('CONTENT');
      wins.push(c ? (c.children.find(x => x.active) || w).name : w.name);
    }
  }
  const out = [];
  for (const root of [u, cc.find('Canvas')]) {
    if (!root) continue;
    for (const b of root.getComponentsInChildren(cc.Button)) {
      const n = b.node;
      if (!n.activeInHierarchy || !b.interactable || !b.enabledInHierarchy) continue;
      const s = spot(n);
      if (!s) continue;
      const on = s[0] >= r.left && s[0] <= r.right && s[1] >= r.top && s[1] <= r.bottom;   // off-screen map buttons too
      out.push({name: n.name, text: texts(n), layer: layerOf(n), path: path(n), red: red(n), on, x: s[0], y: s[1]});
    }
  }
  // wins: open windows bottom to top, by their content panel's name (BagPanel, RadarTaskPrefab ...)
  return JSON.stringify({wins, world: !!((w => w && w.activeInHierarchy)(cc.find('UICanvas/WorldMapUIWrapper/NWorldMapUI'))), buttons: out});
})()
