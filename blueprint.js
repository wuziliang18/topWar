(() => {
  // 作战指挥所's building techs (建造, 合成, 单位, 雷达指挥部): the next level's 图纸 (设计图 or 升级图纸) and gold against
  // the stock, the levels the stock covers in a row (图纸 only), and the techs it waits for (condition_science).
  // Scalar fields only: stringifying game objects hangs the page.
  const D = __require('DataCenter').DATA, U = D.UserData, T = __require('TableManager').TABLE, L = __require('LocalManager').LOCAL;
  const S = __require('ScienceController').default, G = __require('GameTools'), big = n => (G.default || G).GetLargeNumberShow(n);
  const GROUPS = [300000, 310000, 301000, 311000, 320000, 302000, 312000, 321000, 303000, 313000, 322000, 330000];
  const table = U.scienceTableName, all = T.getTableGroup(table);
  const levelOf = g => { const y = U.getScienceByGroupId(g); return y && y.Data ? y.Data.level : 0; };
  const nameOf = id => { const r = T.getTableDataById(table, String(id)); return r ? [L.getText(String(r.name)), r.group_id, r.level] : null; };
  const coin = Number(U.Resource.Coin);
  const rows = GROUPS.map(g => {
    const lv = levelOf(g), next = [];
    for (const k in all) { const r = all[k]; if (r.group_id === g && r.level > lv) next.push(r); }
    next.sort((a, b) => a.level - b.level);
    const r = next[0];
    if (!r) return { name: String(g), lv, max: true };
    const have = U.getItemAmount(Number(r.item_id)), need = Number(r.item_amount);
    let left = have, run = 0;
    for (const x of next) { if (left < Number(x.item_amount)) break; left -= Number(x.item_amount); run++; }
    const wait = String(r.condition_science || '').split(',').filter(Boolean).map(nameOf)
      .filter(c => c && levelOf(c[1]) < c[2]).map(c => c[0] + ' ' + c[2]);
    const cost = S.getScienceLevelUpCoin(r);
    return { name: L.getText(String(r.name)), lv, need, have, run, wait, cost: big(cost), coinOk: coin >= cost };
  });
  return { coin: big(coin), rows };
})()
