const $ = (id) => document.getElementById(id);

let presets = {};
let hints = {};
let templates = [];
let missing = {};
let selected = new Set(['daily_reward', 'free_gacha', 'daily_stamina']);
let configLoaded = false;
let lastTplKey = '';
let lastTaskKey = '';

let shotRect = null;
let dragging = false;
let dragStart = null;
let pendingBox = null;
let suggestedName = '';

async function api(path, options = {}) {
  const init = { method: options.method || 'GET', headers: { 'Content-Type': 'application/json' } };
  if (options.body !== undefined) init.body = JSON.stringify(options.body);
  const res = await fetch(path, init);
  const data = await res.json();
  if (!res.ok || data.error) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

async function refreshDevices() {
  try {
    const data = await api('/api/devices');
    const sel = $('deviceSelect');
    sel.innerHTML = '';
    for (const d of data.devices) {
      const opt = document.createElement('option');
      opt.value = d.adb_port ? `127.0.0.1:${d.adb_port}` : '';
      opt.textContent = `实例 ${d.index} · ${d.name}${d.running ? ' · 运行中' : ' · 未启动'}${d.adb_port ? ' · ' + d.adb_port : ''}`;
      if (!d.adb_port) opt.disabled = true;
      sel.appendChild(opt);
    }
    sel.value = data.serial;
    $('adbInfo').textContent = `adb: ${data.adb_path} · 当前: ${data.serial || '未连接'}`;
  } catch (e) {
    $('adbInfo').textContent = '读取设备失败: ' + e.message;
  }
}

async function refreshStatus() {
  try {
    const s = await api('/api/status');
    const badge = $('statusBadge');
    badge.textContent = s.connected ? `已连接 ${s.serial}` : '未连接';
    badge.classList.toggle('on', !!s.connected);
    templates = s.templates || [];
    missing = s.missing || {};
    $('tplCounter').textContent = `${templates.length} / ${Object.keys(hints).length} 已采集`;
    renderTasks();
    renderTemplates();
    renderLogs(s.logs || []);
    $('startBtn').disabled = s.running || !s.connected;
    $('stopBtn').disabled = !s.running;
    if (!configLoaded) {
      $('threshold').value = s.config.threshold;
      $('interval').value = s.config.step_interval_ms;
      configLoaded = true;
    }
  } catch (e) {
    console.error(e);
  }
}

function renderTasks() {
  const key = JSON.stringify([templates, missing, [...selected]]);
  if (key === lastTaskKey) return;
  lastTaskKey = key;
  const list = $('taskList');
  list.innerHTML = '';
  for (const [id, p] of Object.entries(presets)) {
    const row = document.createElement('label');
    row.className = 'task';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.value = id;
    cb.checked = selected.has(id);
    cb.onchange = () => (cb.checked ? selected.add(id) : selected.delete(id));

    const main = document.createElement('div');
    main.className = 'task-main';
    const name = document.createElement('div');
    name.className = 'task-name';
    name.textContent = p.name;
    const desc = document.createElement('div');
    desc.className = 'task-desc';
    desc.textContent = p.desc;
    const chips = document.createElement('div');
    chips.className = 'chips';
    for (const t of p.templates) {
      const chip = document.createElement('span');
      const miss = !templates.includes(t) && t !== '@story_type';
      chip.className = 'chip' + (miss ? ' miss' : '');
      chip.textContent = t;
      chips.appendChild(chip);
    }
    main.append(name, desc, chips);
    row.append(cb, main);
    list.appendChild(row);
  }
}

function renderTemplates() {
  const host = $('templateList');
  const key = templates.join('|') + '::' + Object.keys(hints).length;
  if (key === lastTplKey) return;
  lastTplKey = key;
  host.innerHTML = '';
  const dl = $('tplNames');
  dl.innerHTML = '';
  for (const name of Object.keys(hints)) {
    const opt = document.createElement('option');
    opt.value = name;
    dl.appendChild(opt);
    const div = document.createElement('div');
    div.className = 'tpl' + (templates.includes(name) ? '' : ' miss');
    if (templates.includes(name)) {
      const img = document.createElement('img');
      img.src = '/api/templates/file?name=' + encodeURIComponent(name);
      div.appendChild(img);
      div.title = '点击删除该模板';
      div.onclick = async () => {
        if (!confirm(`删除模板「${name}」？`)) return;
        await api('/api/templates/delete', { method: 'POST', body: { name } });
        await refreshStatus();
      };
    } else {
      div.title = hints[name] || '点击后在截图上框选';
      div.onclick = () => {
        suggestedName = name;
        $('shot').scrollIntoView({ behavior: 'smooth', block: 'center' });
        alert(`请框选「${name}」\n位置提示：${hints[name] || ''}`);
      };
    }
    const label = document.createElement('span');
    label.textContent = name;
    div.appendChild(label);
    host.appendChild(div);
  }
}

function renderLogs(logs) {
  const box = $('logBox');
  box.innerHTML = logs
    .map((l) => `<div class="log-line ${l.level}"><span class="t">[${l.time}]</span> <span class="m">${escapeHtml(l.text)}</span></div>`)
    .join('');
  box.scrollTop = box.scrollHeight;
}

function escapeHtml(str) {
  return str.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function refreshShot() {
  $('shot').src = '/api/screenshot?ts=' + Date.now();
}

function getShotRect() {
  const img = $('shot');
  const r = img.getBoundingClientRect();
  return { left: r.left, top: r.top, w: r.width, h: r.height, nw: img.naturalWidth, nh: img.naturalHeight };
}

function nativePoint(e) {
  const r = shotRect || getShotRect();
  return {
    x: Math.round((e.clientX - r.left) * (r.nw / r.w)),
    y: Math.round((e.clientY - r.top) * (r.nh / r.h)),
  };
}

function updateSelection(e) {
  const box = $('selBox');
  const left = Math.min(dragStart.x, e.clientX);
  const top = Math.min(dragStart.y, e.clientY);
  const w = Math.abs(e.clientX - dragStart.x);
  const h = Math.abs(e.clientY - dragStart.y);
  box.style.left = left - shotRect.left + 'px';
  box.style.top = top - shotRect.top + 'px';
  box.style.width = w + 'px';
  box.style.height = h + 'px';
}

function nativeBox() {
  const box = $('selBox');
  const sx = shotRect.nw / shotRect.w;
  const sy = shotRect.nh / shotRect.h;
  return {
    x: Math.round(parseFloat(box.style.left) * sx),
    y: Math.round(parseFloat(box.style.top) * sy),
    w: Math.round(parseFloat(box.style.width) * sx),
    h: Math.round(parseFloat(box.style.height) * sy),
  };
}

function showModal(box) {
  pendingBox = box;
  $('cropInfo').textContent = `x=${box.x}, y=${box.y}, 宽=${box.w}, 高=${box.h}`;
  $('tplName').value = suggestedName;
  suggestedName = '';
  $('modal').classList.remove('hidden');
  $('tplName').focus();
}

function initShotEvents() {
  const img = $('shot');
  img.ondragstart = (e) => e.preventDefault();
  img.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || !img.naturalWidth) return;
    shotRect = getShotRect();
    dragging = true;
    dragStart = { x: e.clientX, y: e.clientY };
    $('selBox').style.display = 'block';
    updateSelection(e);
    e.preventDefault();
  });
  window.addEventListener('pointermove', (e) => {
    if (!dragging) return;
    updateSelection(e);
    const n = nativePoint(e);
    $('coordInfo').textContent = `指针坐标: ${n.x}, ${n.y}`;
  });
  window.addEventListener('pointerup', async (e) => {
    if (!dragging) return;
    dragging = false;
    $('selBox').style.display = 'none';
    const box = nativeBox();
    if (box.w > 8 && box.h > 8) {
      showModal(box);
    } else {
      const n = nativePoint(e);
      try {
        await api('/api/tap', { method: 'POST', body: { x: n.x, y: n.y, dry_run: $('dryRun').checked } });
        await refreshStatus();
      } catch (err) {
        alert(err.message);
      }
    }
  });
}

async function loadPresets() {
  const data = await api('/api/presets');
  presets = data.presets;
  hints = data.hints;
}

document.addEventListener('DOMContentLoaded', async () => {
  try {
    await loadPresets();
    await refreshDevices();
    await refreshStatus();
    refreshShot();
    renderTasks();
    renderTemplates();
  } catch (e) {
    alert('初始化失败: ' + e.message);
  }

  $('refreshAll').onclick = async () => { await refreshDevices(); await refreshStatus(); refreshShot(); };
  $('refreshShot').onclick = refreshShot;
  $('connectBtn').onclick = async () => {
    const serial = $('deviceSelect').value;
    if (!serial) return alert('该实例没有可用的 adb 端口，请先启动模拟器。');
    try {
      const r = await api('/api/connect', { method: 'POST', body: { serial } });
      $('adbInfo').textContent = r.output;
      await refreshStatus();
    } catch (e) { alert('连接失败: ' + e.message); }
  };

  $('startBtn').onclick = async () => {
    if (!selected.size) return alert('至少勾选一个任务。');
    const lack = [];
    for (const id of selected) {
      for (const t of missing[id] || []) if (!lack.includes(t)) lack.push(t);
    }
    if (lack.length && !confirm(`这些任务缺少模板：${lack.join('、')}\n仍要启动吗？`)) return;
    const options = {
      play_count: +$('playCount').value,
      upgrade_count: +$('upgradeCount').value,
      story_type: $('storyType').value,
      story_max: +$('storyMax').value,
      stamina_max: +$('staminaMax').value,
    };
    try {
      await api('/api/run', {
        method: 'POST',
        body: { tasks: [...selected], options, dry_run: $('dryRun').checked },
      });
      await refreshStatus();
    } catch (e) { alert('启动失败: ' + e.message); }
  };

  $('stopBtn').onclick = async () => {
    await api('/api/stop', { method: 'POST', body: {} });
    await refreshStatus();
  };

  for (const id of ['threshold', 'interval']) {
    $(id).onchange = async () => {
      try {
        await api('/api/config', {
          method: 'POST',
          body: { threshold: +$('threshold').value, step_interval_ms: +$('interval').value },
        });
      } catch (e) { alert(e.message); }
    };
  }

  $('cancelTpl').onclick = () => $('modal').classList.add('hidden');
  $('saveTpl').onclick = async () => {
    const name = $('tplName').value.trim();
    if (!name) return alert('请输入模板名');
    try {
      await api('/api/capture', { method: 'POST', body: { ...pendingBox, name } });
      $('modal').classList.add('hidden');
      await refreshStatus();
    } catch (e) { alert('保存失败: ' + e.message); }
  };

  initShotEvents();
  setInterval(refreshStatus, 1000);
  setInterval(() => { if ($('autoRefresh').checked && !dragging) refreshShot(); }, 2000);
});
