/* 报价比价系统 前端逻辑（原生 JS，无构建依赖） */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);

  const state = {
    systems: [],            // /api/systems
    selectedSystems: [],    // 勾选的系统 id
    meta: null,             // /api/meta
    form: {
      productLargeId: null,
      destId: null, destCode: '', destName: '', reWhCode: '',
      withStatId: null, statCode: '', statName: '',
      pcs: 1, actual: '', volcbm: '',
      packing: 'WPX', goodsTypes: ['PH'],
      reZip: '', reCity: '', reState: '', reAddr: ''
    },
    destTab: 'dest',
    view: 'loose',
    sortType: 'PRICE',
    category: '',
    keyword: '',
    systemFilter: '',
    lastResult: null,
    systemCounts: {},       // 上次查询各系统返回数量 { id: { ok, validCount, totalChannels, error } }
    filtered: [],
    history: []
  };

  const HISTORY_KEY = 'quote_history_v1';

  // ---------- 工具 ----------
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function num(v) { const n = Number(v); return isFinite(n) ? n : null; }
  function fmt(v, digits) {
    const n = num(v);
    if (n === null) return '-';
    return n.toFixed(digits == null ? 2 : digits);
  }
  function fmtWeight(v) {
    const n = num(v);
    if (n === null) return '-';
    return (Math.round(n * 100) / 100).toString();
  }
  let toastTimer = null;
  function toast(msg) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove('show'), 2800);
  }
  function goodsName(code) {
    const g = (state.meta && state.meta.goodsTypes || []).find(x => x.code === code);
    return g ? g.name : code;
  }
  function remarkText(q) {
    return (q.remarkList || []).map(r => r.remark || '').join('\n');
  }

  // ---------- 初始化 ----------
  async function init() {
    try {
      const [sysRes, metaRes] = await Promise.all([
        fetch('/api/systems').then(r => r.json()),
        fetch('/api/meta?system=kld').then(r => r.ok ? r.json() : null).catch(() => null)
      ]);
      state.systems = (sysRes.systems || []).filter(s => s.enabled);
      state.meta = metaRes;
      if (!state.meta) {
        const first = state.systems[0];
        if (first) {
          state.meta = await fetch('/api/meta?system=' + encodeURIComponent(first.id)).then(r => r.ok ? r.json() : null).catch(() => null);
        }
      }
      if (!state.meta) state.meta = { productLarge: [], warehouses: [], destinations: [], fbaWarehouses: [], goodsTypes: [{ code: 'PH', name: '普货' }], packings: [{ code: 'WPX', name: 'WPX' }] };
    } catch (e) {
      toast('初始化失败：' + e.message);
      return;
    }
    state.selectedSystems = state.systems.map(s => s.id);
    if (!state.meta.destinations || !state.meta.destinations.length) {
      toast('未获取到目的地数据，请检查后端与网络');
    }
    renderSystems();
    renderTabs();
    renderSelects();
    bindEvents();
    renderDestList();
    loadHistory();
  }

  function renderSystems() {
    const row = $('systemsRow');
    row.innerHTML = '<span style="color:#888">数据来源：</span>' + state.systems.map(s => {
      const c = state.systemCounts[s.id];
      let suffix = '';
      if (c) {
        suffix = c.ok
          ? `<span class="sys-count" title="渠道 ${esc(c.totalChannels)} 个，有效报价 ${esc(c.validCount)} 条">（${esc(c.validCount)}）</span>`
          : `<span class="sys-count err" title="${esc(c.error || '查询失败')}">（失败）</span>`;
      }
      return `<label title="${esc(s.label)}"><input type="checkbox" data-sys="${esc(s.id)}" ${state.selectedSystems.includes(s.id) ? 'checked' : ''}> ${esc(s.label)}${suffix}</label>`;
    }).join('') + '<span style="color:#aaa;font-size:12px">（可同时勾选多个系统对比报价）</span>';
    row.querySelectorAll('input[type=checkbox]').forEach(cb => {
      cb.addEventListener('change', () => {
        state.selectedSystems = [...row.querySelectorAll('input[type=checkbox]:checked')].map(c => c.dataset.sys);
      });
    });
  }

  function renderTabs() {
    const tabs = [{ id: null, name: '全部产品' }].concat(state.meta.productLarge || []);
    $('productTabs').innerHTML = tabs.map(t =>
      `<div class="tab ${state.form.productLargeId === t.id ? 'active' : ''}" data-plid="${t.id === null ? '' : t.id}">${esc(t.name)}</div>`
    ).join('');
    $('productTabs').querySelectorAll('.tab').forEach(el => {
      el.addEventListener('click', () => {
        const v = el.dataset.plid;
        state.form.productLargeId = v === '' ? null : Number(v);
        renderTabs();
      });
    });
  }

  function renderSelects() {
    const m = state.meta;
    // 转运仓
    const stats = m.warehouses || [];
    $('statSelect').innerHTML = stats.map(w => `<option value="${w.id}" data-code="${esc(w.code)}">${esc(w.name)}</option>`).join('');
    if (stats.length) {
      const def = stats.find(w => w.code === 'FY') || stats[0];
      $('statSelect').value = def.id;
      state.form.withStatId = def.id; state.form.statCode = def.code; state.form.statName = def.name;
    }
    // 包装 / 货物类型
    const packings = m.packings || [{ code: 'WPX', name: 'WPX' }];
    $('packingSelect').innerHTML = packings.map(p => `<option value="${esc(p.code)}">${esc(p.name)}</option>`).join('');
    state.form.packing = packings[0].code;
    const goods = m.goodsTypes || [{ code: 'PH', name: '普货' }];
    $('goodsSelect').innerHTML = goods.map(g => `<option value="${esc(g.code)}">${esc(g.name)}</option>`).join('');
    state.form.goodsTypes = [goods[0].code];
    $('goodsSelect').value = goods[0].code;
  }

  // ---------- 目的地选择器 ----------
  function openDestPanel(show) {
    $('destPanel').classList.toggle('show', show);
  }
  function renderDestList() {
    const kw = ($('destSearch').value || '').trim().toLowerCase();
    const body = $('destList');
    if (state.destTab === 'dest') {
      let list = (state.meta.destinations || []).slice();
      if (kw) list = list.filter(d => (d.destCode || '').toLowerCase().includes(kw) || (d.destName || '').toLowerCase().includes(kw));
      list.sort((a, b) => (a.destCode || '').localeCompare(b.destCode || ''));
      const groups = {};
      list.forEach(d => { const k = (d.destCode || '#')[0].toUpperCase(); (groups[k] = groups[k] || []).push(d); });
      let html = '';
      Object.keys(groups).sort().forEach(k => {
        html += `<div class="dp-group-title">${esc(k)}</div><div class="dp-grid">` +
          groups[k].map(d => `<div class="dp-item" data-kind="dest" data-id="${d.id}" data-code="${esc(d.destCode)}" data-name="${esc(d.destName)}" title="${esc(d.destCode + '/' + d.destName)}">${esc(d.destName)}</div>`).join('') + '</div>';
      });
      body.innerHTML = html || '<div class="empty">暂无数据</div>';
    } else {
      let list = (state.meta.fbaWarehouses || []).slice();
      if (kw) list = list.filter(f => (f.whCode || '').toLowerCase().includes(kw) || (f.whName || '').toLowerCase().includes(kw) || (f.destName || '').toLowerCase().includes(kw) || (f.destCode || '').toLowerCase().includes(kw));
      list.sort((a, b) => (a.whCode || '').localeCompare(b.whCode || ''));
      const html = list.map(f =>
        `<div class="dp-item" style="width:50%" data-kind="fba" data-destid="${f.destId || f.id}" data-code="${esc(f.destCode)}" data-name="${esc(f.destName)}" data-wh="${esc(f.whCode)}" title="${esc(f.destName + ' ' + f.whCode + ' ' + f.whName)}">${esc(f.whCode)} <span style="color:#999">${esc(f.whName)}</span></div>`
      ).join('');
      body.innerHTML = html || '<div class="empty">暂无数据</div>';
    }
    body.querySelectorAll('.dp-item').forEach(el => {
      el.addEventListener('click', (ev) => {
        ev.stopPropagation();
        if (el.dataset.kind === 'dest') {
          state.form.destId = Number(el.dataset.id);
          state.form.destCode = el.dataset.code;
          state.form.destName = el.dataset.name;
          state.form.reWhCode = '';
          $('destInput').value = `${el.dataset.code}/${el.dataset.name}`;
        } else {
          state.form.destId = Number(el.dataset.destid);
          state.form.destCode = el.dataset.code;
          state.form.destName = el.dataset.name;
          state.form.reWhCode = el.dataset.wh;
          $('destInput').value = `${el.dataset.code}/${el.dataset.name} ${el.dataset.wh}`;
        }
        openDestPanel(false);
      });
    });
  }

  // ---------- 事件绑定 ----------
  function bindEvents() {
    // 目的地
    $('destInput').addEventListener('click', (e) => { e.stopPropagation(); openDestPanel(!$('destPanel').classList.contains('show')); });
    $('destPanel').addEventListener('click', (e) => e.stopPropagation());
    document.addEventListener('click', () => openDestPanel(false));
    $('destSearch').addEventListener('input', renderDestList);
    document.querySelectorAll('.dp-tab').forEach(t => {
      t.addEventListener('click', () => {
        state.destTab = t.dataset.tab;
        document.querySelectorAll('.dp-tab').forEach(x => x.classList.toggle('active', x === t));
        renderDestList();
      });
    });

    // 转运仓 / 包装 / 货物类型
    $('statSelect').addEventListener('change', () => {
      const opt = $('statSelect').selectedOptions[0];
      state.form.withStatId = Number(opt.value);
      state.form.statCode = opt.dataset.code;
      state.form.statName = opt.textContent;
    });
    $('packingSelect').addEventListener('change', () => { state.form.packing = $('packingSelect').value; });
    $('goodsSelect').addEventListener('change', () => { state.form.goodsTypes = [$('goodsSelect').value]; });

    // 更多条件
    $('moreBtn').addEventListener('click', () => $('morePanel').classList.toggle('show'));
    $('clearMoreBtn').addEventListener('click', () => {
      ['zipInput', 'cityInput', 'stateInput', 'addrInput'].forEach(id => $(id).value = '');
    });
    $('confirmMoreBtn').addEventListener('click', () => {
      state.form.reZip = $('zipInput').value.trim();
      state.form.reCity = $('cityInput').value.trim();
      state.form.reState = $('stateInput').value.trim();
      state.form.reAddr = $('addrInput').value.trim();
      $('morePanel').classList.remove('show');
    });

    // 查价
    $('quoteBtn').addEventListener('click', runQuote);

    // 工具条
    $('categoryFilter').addEventListener('change', () => { state.category = $('categoryFilter').value; renderTable(); });
    $('systemFilter').addEventListener('change', () => { state.systemFilter = $('systemFilter').value; renderTable(); });
    $('keywordInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') { state.keyword = $('keywordInput').value.trim(); renderTable(); } });
    $('keywordInput').addEventListener('input', () => { if ($('keywordInput').value.trim() === '' && state.keyword !== '') { state.keyword = ''; renderTable(); } });
    $('sortSelect').addEventListener('change', () => { state.sortType = $('sortSelect').value; if (state.lastResult) { state.lastResult.query.sortType = state.sortType; renderTable(); } });
    document.querySelectorAll('.view-toggle span').forEach(s => {
      s.addEventListener('click', () => {
        state.view = s.dataset.view;
        document.querySelectorAll('.view-toggle span').forEach(x => x.classList.toggle('active', x === s));
        renderTable();
      });
    });

    // 结果区事件委托（明细 / 备注）
    $('resultWrap').addEventListener('click', (e) => {
      const a = e.target.closest('[data-act]');
      if (!a) return;
      const idx = Number(a.dataset.idx);
      const q = state.filtered[idx];
      if (!q) return;
      if (a.dataset.act === 'detail') showDetail(q);
      if (a.dataset.act === 'remark') showRemark(q);
    });

    // 弹窗
    $('modalClose').addEventListener('click', () => $('modalMask').classList.remove('show'));
    $('modalMask').addEventListener('click', (e) => { if (e.target === $('modalMask')) $('modalMask').classList.remove('show'); });

    // 历史
    $('historyBtn').addEventListener('click', (e) => { e.stopPropagation(); $('historyPanel').classList.toggle('show'); });
    $('historyPanel').addEventListener('click', (e) => e.stopPropagation());
    document.addEventListener('click', () => $('historyPanel').classList.remove('show'));
    $('clearHistoryBtn').addEventListener('click', () => { state.history = []; saveHistory(); renderHistory(); });
  }

  // ---------- 查价 ----------
  function collectForm() {
    const f = state.form;
    f.pcs = $('pcsInput').value === '' ? '' : Number($('pcsInput').value);
    f.actual = $('actualInput').value;
    f.volcbm = $('volInput').value;
    return f;
  }

  async function runQuote() {
    const f = collectForm();
    if (!state.selectedSystems.length) { toast('请至少勾选一个数据来源系统'); return; }
    if (f.destId == null) { toast('请先选择目的地'); return; }
    if (!(Number(f.pcs) >= 1)) { toast('请填写件数（≥1）'); return; }
    if (!(Number(f.actual) > 0) && !(Number(f.volcbm) > 0)) { toast('请填写实重或体积'); return; }
    if (!f.withStatId) { toast('请先选择转运仓'); return; }

    const btn = $('quoteBtn');
    btn.disabled = true; btn.textContent = '查询中...';
    state.systemCounts = {};
    renderSystems();
    try {
      const payload = {
        systems: state.selectedSystems,
        productLargeId: f.productLargeId,
        destId: f.destId, destCode: f.destCode, destName: f.destName,
        withStatId: f.withStatId, statCode: f.statCode, statName: f.statName,
        pcs: f.pcs, actual: f.actual, volcbm: f.volcbm,
        packing: f.packing, goodsTypes: f.goodsTypes,
        reWhCode: f.reWhCode || '',
        reZip: f.reZip || '', reCity: f.reCity || '', reState: f.reState || '', reAddr: f.reAddr || '',
        sortType: state.sortType
      };
      const res = await fetch('/api/quote', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || ('HTTP ' + res.status));
      state.lastResult = data;
      state.category = ''; state.keyword = ''; state.systemFilter = '';
      $('keywordInput').value = '';
      renderResult();
      pushHistory(payload, data);
    } catch (e) {
      toast('查价失败：' + e.message);
    } finally {
      btn.disabled = false; btn.textContent = '查价';
    }
  }

  // ---------- 结果渲染 ----------
  function condText(q) {
    const parts = [q.statName || '', q.destName || '', (q.goodsTypes || []).map(goodsName).join('/'), `${q.pcs}件`, `${q.actual}KG`, `${q.volcbm}CBM`];
    const addr = [q.reZip, q.reCity, q.reState, q.reAddr].filter(x => x);
    return parts.join('/ ') + (addr.length ? '/ ' + addr.join('/ ') : '');
  }

  function renderResult() {
    const d = state.lastResult;
    if (!d) return;
    const q = d.query;
    $('summaryCond').textContent = '查询条件： ' + condText(q);
    $('summaryCount').textContent = `共${d.aggregate.validCount}条报价`;

    // 各系统统计（并回写到“数据来源”系统名后的括号数量）
    state.systemCounts = {};
    (d.results || []).forEach(r => {
      state.systemCounts[r.system] = { ok: !!r.ok, validCount: r.validCount || 0, totalChannels: r.totalChannels || 0, error: r.error || '' };
    });
    renderSystems();
    $('sysStats').innerHTML = (d.results || []).map(r => {
      if (!r.ok) return `<span class="sys-stat err">${esc(r.label)}：${esc(r.error || '失败')}</span>`;
      const exc = (r.exceptionSummary || []).slice(0, 4).map(x => `${x.reason} ${x.count}`).join('、');
      return `<span class="sys-stat">${esc(r.label)}：有效 ${r.validCount} / 渠道 ${r.totalChannels}${exc ? '（异常：' + esc(exc) + '）' : ''}</span>`;
    }).join('');

    // 类目筛选
    const cats = [...new Set((d.quotes || []).map(x => x.productCategoryName).filter(Boolean))];
    $('categoryFilter').innerHTML = '<option value="">全部产品类目</option>' + cats.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('');
    $('categoryFilter').value = state.category;

    // 系统筛选
    const sysOpts = (d.results || []).filter(r => r.ok);
    if (sysOpts.length > 1) {
      $('systemFilter').style.display = '';
      $('systemFilter').innerHTML = '<option value="">全部系统</option>' + sysOpts.map(r => `<option value="${esc(r.system)}">${esc(r.label)}</option>`).join('');
      $('systemFilter').value = state.systemFilter;
    } else {
      $('systemFilter').style.display = 'none';
    }
    $('sortSelect').value = state.sortType;

    renderTable();
  }

  function renderTable() {
    const d = state.lastResult;
    const wrap = $('resultWrap');
    if (!d) return;
    let qs = (d.quotes || []).slice();
    if (state.category) qs = qs.filter(q => q.productCategoryName === state.category);
    if (state.systemFilter) qs = qs.filter(q => q.system === state.systemFilter);
    if (state.keyword) {
      const kw = state.keyword.toLowerCase();
      qs = qs.filter(q => remarkText(q).toLowerCase().includes(kw) || (q.productName || '').toLowerCase().includes(kw));
    }
    if (state.sortType === 'SCORE') qs.sort((a, b) => ((b.score ?? -1) - (a.score ?? -1)) || ((a.totalChargeStandard ?? 1e18) - (b.totalChargeStandard ?? 1e18)));
    else if (state.sortType === 'UNIT') qs.sort((a, b) => (a.totalChargeUnitSum ?? 1e18) - (b.totalChargeUnitSum ?? 1e18));
    else qs.sort((a, b) => (a.totalChargeStandard ?? 1e18) - (b.totalChargeStandard ?? 1e18));
    state.filtered = qs;

    if (!qs.length) {
      wrap.innerHTML = '<div class="empty">暂无数据</div>';
      return;
    }
    if (state.view === 'loose') wrap.innerHTML = renderLoose(qs);
    else wrap.innerHTML = renderCompact(qs);
  }

  function badges(q) {
    let b = '';
    if (q.isLowestTotal) b += '<span class="badge badge-gold">总价最低</span>';
    if (q.isBestScore) b += '<span class="badge badge-green">综合最优</span>';
    if (q.isLowestUnit && !q.isLowestTotal) b += '<span class="badge badge-blue">单价最低</span>';
    return b;
  }

  function productCell(q) {
    return `<div class="pname">${esc(q.productName)}${badges(q)}${q.productCode && q.productCode !== q.productName ? `<span class="pcode">${esc(q.productCode)}</span>` : ''}</div>
      <div class="sub">材积除以数：${esc(q.divSize == null ? '-' : q.divSize)}</div>
      <div class="sub">运费计算公式：${esc(q.formulaYf || '-')}</div>
      <div class="sub">可用货物类型：${esc(q.usableGoodsTypes || '')}</div>`;
  }
  function agingText(q) { return q.agingText || (q.aging ? `${fmtWeight(q.aging)}天` : '未设置时效'); }

  function renderLoose(qs) {
    const rows = qs.map((q, i) => {
      const cls = [q.isLowestTotal ? 'best-total' : '', q.isBestScore ? 'best-score' : ''].join(' ').trim();
      const hasRemark = (q.remarkList || []).length > 0;
      return `<tr class="${cls}">
        <td><span class="sys-tag">${esc(q.systemLabel)}</span></td>
        <td>${productCell(q)}</td>
        <td>${esc(q.productCategoryName || '-')}</td>
        <td>${agingText(q)}</td>
        <td>${esc(q.destName || '-')}</td>
        <td>${fmtWeight(q.weig)}${esc(q.chargeUnit || 'KG')}</td>
        <td><span class="price">¥${fmt(q.totalChargeUnitSum)}/${esc(q.chargeUnit || 'KG')}</span></td>
        <td><span class="total">￥${fmt(q.totalChargeStandard)}</span> <a data-act="detail" data-idx="${i}">| 明细</a></td>
        <td>${hasRemark ? `<a data-act="remark" data-idx="${i}">备注</a>` : '<span style="color:#bbb">无备注</span>'}</td>
      </tr>`;
    }).join('');
    return `<table class="result"><thead><tr>
      <th>代理</th><th>销售产品</th><th>产品类目</th><th>参考时效</th><th>目的地名称</th><th>计费重</th><th>单价</th><th>预估总价</th><th>操作</th>
    </tr></thead><tbody>${rows}</tbody></table>`;
  }

  function renderCompact(qs) {
    const rows = qs.map((q, i) => {
      const cls = [q.isLowestTotal ? 'best-total' : '', q.isBestScore ? 'best-score' : ''].join(' ').trim();
      const hasRemark = (q.remarkList || []).length > 0;
      return `<tr class="${cls}">
        <td>${i + 1}</td>
        <td><span class="sys-tag">${esc(q.systemLabel)}</span></td>
        <td><div class="pname">${esc(q.productName)}${badges(q)}</div></td>
        <td>${esc(q.productCode || '-')}</td>
        <td>${esc(q.productCategoryName || '-')}</td>
        <td>${fmtWeight(q.weig)}</td>
        <td>${fmt(q.totalChargeUnitSum)}</td>
        <td><span class="total">${fmt(q.totalChargeStandard)}</span></td>
        <td>${fmt(q.chargeYf)}</td>
        <td>${fmt(q.otherfeeStandard)}</td>
        <td>${esc(q.formulaYf || '-')}</td>
        <td>${esc(q.divSize == null ? '-' : q.divSize)}</td>
        <td>${esc(q.usableGoodsTypes || '')}</td>
        <td>${agingText(q)}</td>
        <td><a data-act="detail" data-idx="${i}">明细</a>${hasRemark ? ` <a data-act="remark" data-idx="${i}">备注</a>` : ''}</td>
      </tr>`;
    }).join('');
    return `<table class="result"><thead><tr>
      <th>序号</th><th>代理</th><th>销售产品</th><th>产品描述</th><th>产品类目</th><th>计费重</th><th>单价(CNY)</th><th>总费用(CNY)</th><th>运费(CNY)</th><th>附加费(CNY)</th><th>运费计算公式</th><th>材积除以数</th><th>可用货物类型</th><th>时效</th><th>操作</th>
    </tr></thead><tbody>${rows}</tbody></table>`;
  }

  // ---------- 弹窗 ----------
  function openModal(title, html) {
    $('modalTitle').textContent = title;
    $('modalBody').innerHTML = html;
    $('modalMask').classList.add('show');
  }

  function showDetail(q) {
    const fees = (q.otherfeeList || []).map(f => `<tr>
      <td>${esc(f.ardedName || '')}</td><td>${fmt(f.charge)}</td><td>${esc(f.formula || '')}</td><td>${esc(f.remark || '')}</td>
    </tr>`).join('');
    const fuelPct = q.fuelRate != null ? (q.fuelRate * 100).toFixed(2) + '%' : '-';
    const html = `
      <div class="kv">
        <span class="k">代理</span><span>${esc(q.systemLabel)}</span>
        <span class="k">产品类目</span><span>${esc(q.productCategoryName || '-')}</span>
        <span class="k">目的地</span><span>${esc(q.destName || '-')}</span>
        <span class="k">计费重</span><span>${fmtWeight(q.weig)} ${esc(q.chargeUnit || 'KG')}</span>
        <span class="k">材积除以数</span><span>${esc(q.divSize == null ? '-' : q.divSize)}</span>
        <span class="k">计费规则</span><span>${esc(q.ruleFlipName || '-')}</span>
        <span class="k">分区</span><span>${esc(q.zoneSchemeZoneName || '-')}</span>
        <span class="k">燃油率</span><span>${fuelPct}</span>
        <span class="k">运费（含燃油）</span><span>￥${fmt(q.chargeYf)}</span>
        <span class="k">运费（不含燃油）</span><span>￥${fmt(q.chargeYfNoFuel)}</span>
        <span class="k">燃油费</span><span>￥${fmt(q.fuelCharge)}</span>
        <span class="k">附加费合计</span><span>￥${fmt(q.otherfeeStandard)}</span>
        <span class="k">预估总价</span><span><b class="total">￥${fmt(q.totalChargeStandard)}</b></span>
        <span class="k">单价</span><span><b class="price">¥${fmt(q.totalChargeUnitSum)}/${esc(q.chargeUnit || 'KG')}</b></span>
      </div>
      <div style="margin:6px 0"><span class="k" style="color:#888">运费公式：</span>${esc(q.formulaYf || '-')}</div>
      <h4 style="margin:12px 0 4px;color:#253470">其他费用明细</h4>
      ${fees ? `<table><thead><tr><th>费用名称</th><th>金额(CNY)</th><th>计算公式</th><th>说明</th></tr></thead><tbody>${fees}</tbody></table>` : '<div style="color:#888;font-size:13px">无附加费用</div>'}
      <h4 style="margin:12px 0 4px;color:#253470">综合评分</h4>
      <div class="kv">
        <span class="k">价格分</span><span>${q.priceScore ?? '-'}</span>
        <span class="k">费用透明度分</span><span>${q.feeScore ?? '-'}</span>
        <span class="k">时效分</span><span>${q.agingScore ?? '-'}</span>
        <span class="k">综合评分</span><span><b>${q.score ?? '-'}</b>（价格分×0.8 + 费用透明度分×0.1 + 时效分×0.1）</span>
      </div>`;
    openModal('费用明细 - ' + (q.productName || ''), html);
  }

  function showRemark(q) {
    const remarks = (q.remarkList || []).map((r, i) => `<pre>${esc(r.remark || '')}</pre>`).join('');
    openModal('备注 - ' + (q.productName || ''), remarks || '<div class="empty">无备注</div>');
  }

  // ---------- 历史记录 ----------
  function loadHistory() {
    try { state.history = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]'); } catch (e) { state.history = []; }
    renderHistory();
  }
  function saveHistory() {
    try { localStorage.setItem(HISTORY_KEY, JSON.stringify(state.history.slice(0, 10))); } catch (e) { /* ignore */ }
  }
  function pushHistory(payload, data) {
    const q = data.query;
    const item = {
      ts: Date.now(),
      payload: {
        systems: payload.systems, productLargeId: payload.productLargeId,
        destId: payload.destId, destCode: payload.destCode, destName: payload.destName,
        withStatId: payload.withStatId, statCode: payload.statCode, statName: payload.statName,
        pcs: payload.pcs, actual: payload.actual, volcbm: payload.volcbm,
        packing: payload.packing, goodsTypes: payload.goodsTypes, reWhCode: payload.reWhCode,
        reZip: payload.reZip, reCity: payload.reCity, reState: payload.reState, reAddr: payload.reAddr
      },
      summary: condText(q)
    };
    state.history = [item].concat(state.history.filter(h => h.summary !== item.summary)).slice(0, 10);
    saveHistory();
    renderHistory();
  }
  function renderHistory() {
    const list = $('historyList');
    if (!state.history.length) { list.innerHTML = '<div class="hp-empty">暂无查询历史</div>'; return; }
    list.innerHTML = state.history.map((h, i) => {
      const d = new Date(h.ts);
      const t = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
      return `<div class="hp-item" data-hi="${i}">${esc(h.summary)}<div class="hp-time">${t}</div></div>`;
    }).join('');
    list.querySelectorAll('.hp-item').forEach(el => {
      el.addEventListener('click', () => {
        const h = state.history[Number(el.dataset.hi)];
        if (!h) return;
        restoreForm(h.payload);
        $('historyPanel').classList.remove('show');
        runQuote();
      });
    });
  }
  function restoreForm(p) {
    const f = state.form;
    Object.assign(f, {
      productLargeId: p.productLargeId, destId: p.destId, destCode: p.destCode, destName: p.destName,
      reWhCode: p.reWhCode || '', withStatId: p.withStatId, statCode: p.statCode, statName: p.statName,
      pcs: p.pcs, actual: p.actual, volcbm: p.volcbm, packing: p.packing, goodsTypes: p.goodsTypes || ['PH'],
      reZip: p.reZip || '', reCity: p.reCity || '', reState: p.reState || '', reAddr: p.reAddr || ''
    });
    state.selectedSystems = (p.systems || []).filter(s => state.systems.some(x => x.id === s));
    if (!state.selectedSystems.length) state.selectedSystems = state.systems.map(s => s.id);
    renderSystems();
    renderTabs();
    $('statSelect').value = f.withStatId;
    $('destInput').value = `${f.destCode}/${f.destName}` + (f.reWhCode ? ' ' + f.reWhCode : '');
    $('packingSelect').value = f.packing;
    $('goodsSelect').value = (f.goodsTypes || ['PH'])[0];
    $('pcsInput').value = f.pcs;
    $('actualInput').value = f.actual;
    $('volInput').value = f.volcbm;
    $('zipInput').value = f.reZip; $('cityInput').value = f.reCity;
    $('stateInput').value = f.reState; $('addrInput').value = f.reAddr;
  }

  document.addEventListener('DOMContentLoaded', init);
})();
