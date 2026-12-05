// Evaluated in the page: every building and troop on the home island with kind, level and its CSS-pixel screen spot.
(() => {
  const home = cc.find('Canvas/HomeMap/BuildingNode');
  if (!home || !cc.Camera.main) return '[]';             // not on the home island (world map, battle, loading)
  const cam = cc.Camera.main, cw = cam.node.convertToWorldSpaceAR(cc.v2(0, 0));
  const r = cc.game.canvas.getBoundingClientRect(), d = cc.view.getDesignResolutionSize();
  const k = cam.zoomRatio * r.height / d.height;          // CSS px per world unit
  const out = [];
  for (const n of home.children) {
    if (!n.active) continue;
    const w = n.convertToWorldSpaceAR(cc.v2(0, 0));
    const x = r.left + r.width / 2 + (w.x - cw.x) * k, y = r.top + r.height / 2 - (w.y - cw.y) * k;
    const c = n.getComponent('BuildingItem'), a = n.getComponent('ArmyItem');
    if (c && c._cfgData) {
      // an army building's production queue: 0 = idle (it can merge and train), undefined for other buildings
      const d = c.BuildingData || c._BuildingData, queue = d ? d.CurProductNum : undefined;
      out.push({group: c._cfgData.group, prefab: c._cfgData.prefab, level: c._Level, pos: c._Pos,
                id: String(c._UserBuildingId), merge: !!c.MergeEnable, idle: queue === 0, queue, x, y});
    }
    else if (a)                                           // troops: 'army101' tanks, 'army201' ships, 'army301' planes
      // Normal is false while a fresh unit is still faded in (just trained): it cannot be merged yet
      out.push({group: 'army' + a._GroupId, level: a._Level, pos: a._Pos, id: String(a._Id),
                merge: !!a.MergeEnable, ready: a.Normal !== false, x, y});
  }
  return JSON.stringify(out);
})()
