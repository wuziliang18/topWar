(() => {
  // 军火库 slots and what each lacks for its next level, counted in 3级 parts (the highest the 强化部件 factory makes,
  // and its only recipe that picks the kind). A slot levels up with 2 more of its level in stock (the fitted one is
  // the third); stock below that level merges up 3 to 1. Slots of the same kind share the stock: the one lacking
  // fewest (then 陆 空 海) takes its parts first, the next counts what is left. todo: slots lacking some, fewest first,
  // then 陆 空 海.
  // make: the factory's 3级 recipe for the slot's kind.
  const U = __require('DataCenter').DATA.UserData, T = __require('TableManager').TABLE, L = __require('LocalManager').LOCAL;
  const item = id => T.getTableDataById('item', String(id));
  const lackOf = (stock, lv) => {
    for (let k = 0; k <= Math.pow(3, lv); k++) {
      let carry = 0;
      for (let l = 1; l <= lv; l++) {
        const c = (stock[l] || 0) + (l === 3 ? k : 0) + carry;
        if (l === lv) { if (c >= 2) return k; } else carry = Math.floor(c / 3);
      }
    }
    return null;
  };
  const take = (stock, lv, k) => {   // what is left after a slot of level lv levels up with k 3级 parts made for it
    const left = { ...stock, 3: (stock[3] || 0) + k };
    let carry = 0;
    for (let l = 1; l < lv; l++) { const c = (left[l] || 0) + carry; left[l] = c % 3; carry = Math.floor(c / 3); }
    left[lv] = (left[lv] || 0) + carry - 2;
    return left;
  };
  const stock = {};
  for (const it of U.getItemsByType(20)) {
    const s = stock[it._data.group] || (stock[it._data.group] = {});
    s[it._data.level] = (s[it._data.level] || 0) + it._amount;
  }
  const make = {};
  for (const r of Object.values(T._tableMap.manufacture)) {
    const res = r && r.show && /3500005/.test(r.needItem || '') && item(r.results);
    if (res) make[res.group] = r.id;
  }
  const rows = [];
  [[101, '陆军'], [301, '空军'], [201, '海军']].forEach(([type, army], ai) => {
    for (let pos = 1; pos <= 5; pos++) {      // the tab's slots as 强化 numbers them (Posnode 1..5), _pos 2..6
      const e = U.ArmyEquips.find(x => x._armyType === type && x._pos === pos + 1), d = e && item(e._itemId);
      rows.push(d ? { army, pos, name: L.getText(d.name), lv: d.level, ai, make: make[d.group] || null, group: d.group }
                  : { army, pos, name: '空', lv: 0, ai, make: null, lack: null });
    }
  });
  const lackNow = r => { r.lack = r.lv >= 10 ? null : lackOf(stock[r.group] || {}, r.lv); };
  const pending = rows.filter(r => r.group);
  pending.forEach(lackNow);
  for (;;) {
    const r = pending.filter(x => x.lack !== null).sort((a, b) => a.lack - b.lack || a.ai - b.ai)[0];
    if (!r) break;
    pending.splice(pending.indexOf(r), 1);
    stock[r.group] = take(stock[r.group] || {}, r.lv, r.lack);
    pending.filter(x => x.group === r.group).forEach(lackNow);
  }
  const stones = [3500005, 3500006, 3500007, 3500008].map(i => [L.getText(item(i).name), U.getItemAmount(i)]);
  const todo = rows.filter(r => r.lack > 0 && r.make).sort((a, b) => a.lack - b.lack || a.ai - b.ai);
  const ore = U.getItemAmount(3500009);   // 矿石残渣: the factory's 1级强化部件宝箱 takes 200 of it
  return { ore, boxes: Math.floor(ore / 200), stones, can3: Math.min(...stones.map(s => s[1])), rows, todo };
})()
