/**
 * Roomba Map Editor — Main JavaScript Module
 * Vanilla JS, no frameworks.
 */

// ============================================================
// State
// ============================================================

const state = {
  robot: null,
  maps: [],
  currentMapId: null,
  rooms: [],         // full room objects from API
  selectedRooms: new Set(),   // Set of region_id strings
  currentTool: 'select',      // 'select' | 'split'
  splitPoints: [],             // [{x,y}] in canvas coords
  splitRoomId: null,           // region_id of room being split
  favorites: [],
  missions: [],
  mapImage: null,              // HTMLImageElement
  canvasScale: 1,              // pixel ratio for HiDPI
  sseSource: null,
  importPollingTimer: null,
};

// ============================================================
// Utility helpers
// ============================================================

function toast(msg, type = 'info', duration = 3500) {
  const c = document.getElementById('toast-container');
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = msg;
  c.appendChild(el);
  setTimeout(() => el.remove(), duration);
}

// Detect base path for HA Ingress support
const BASE = (() => {
  const p = window.location.pathname;
  // HA ingress URLs look like /api/hassio_ingress/<token>/ or /api/hassio_ingress/<token>//
  if (p.includes('/api/hassio_ingress/')) {
    return p.replace(/\/+$/, '');  // strip ALL trailing slashes
  }
  return '';  // direct access, no prefix needed
})();

async function api(method, path, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(BASE + '/api' + path, opts);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try { const j = await res.json(); msg = j.detail || j.message || msg; } catch {}
    throw new Error(msg);
  }
  if (res.status === 204) return null;
  return res.json();
}

function formatDuration(seconds) {
  if (!seconds && seconds !== 0) return '—';
  const m = Math.floor(seconds / 60), s = seconds % 60;
  return `${m}m ${s}s`;
}

function formatDate(iso) {
  if (!iso) return '—';
  try {
    return new Date(iso).toLocaleString('de-DE', {
      day: '2-digit', month: '2-digit', year: 'numeric',
      hour: '2-digit', minute: '2-digit'
    });
  } catch { return iso; }
}

function lerp(a, b, t) { return a + (b - a) * t; }

// Convert hex color to rgba string
function hexToRgba(hex, alpha = 0.35) {
  const c = hex.replace('#', '');
  const r = parseInt(c.slice(0,2),16);
  const g = parseInt(c.slice(2,4),16);
  const b = parseInt(c.slice(4,6),16);
  return `rgba(${r},${g},${b},${alpha})`;
}

// Generate a default color palette for rooms that have no color
const PALETTE = [
  '#e94560','#0f8ea8','#4caf50','#ff9800','#9c27b0',
  '#00bcd4','#cddc39','#ff5722','#607d8b','#795548',
];
function roomColor(room, index) {
  return room.color || PALETTE[index % PALETTE.length];
}

// ============================================================
// Tab switching
// ============================================================

function switchTab(name) {
  document.querySelectorAll('.tab-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.tab === name);
    b.setAttribute('aria-selected', b.dataset.tab === name ? 'true' : 'false');
  });
  document.querySelectorAll('.tab-panel').forEach(p => {
    p.classList.toggle('active', p.id === `tab-${name}`);
  });

  if (name === 'raeume') loadRooms();
  if (name === 'favoriten') { loadFavorites(); loadMissions(); }
}

// ============================================================
// Robot status
// ============================================================

function updateHeaderStatus(robot) {
  if (!robot) return;
  document.getElementById('robot-name').textContent = robot.name || 'Roomba';

  const badge = document.getElementById('status-badge');
  const statusMap = {
    run: 'Reinigt',
    charge: 'Lädt',
    stop: 'Gestoppt',
    idle: 'Bereit',
    pause: 'Pausiert',
    dock: 'Docking',
    error: 'Fehler',
  };
  const status = robot.status || 'idle';
  badge.textContent = statusMap[status] || status;
  badge.className = 'status-badge';
  if (status === 'run') badge.classList.add('cleaning');
  if (status === 'error') badge.classList.add('error');
  if (status === 'charge') badge.classList.add('charging');

  const pct = robot.battery ?? 0;
  document.getElementById('battery-pct').textContent = `${pct}%`;
  const fill = document.getElementById('battery-fill');
  const w = Math.max(0, Math.min(1, pct / 100)) * 17;
  fill.setAttribute('width', w.toFixed(1));
  fill.setAttribute('fill', pct < 20 ? '#e74c3c' : pct < 50 ? '#f39c12' : '#2ecc71');

  const wifi = document.getElementById('wifi-indicator');
  wifi.className = 'wifi-indicator ' + (robot.connected ? 'connected' : 'disconnected');

  // Settings tab robot info
  document.getElementById('info-name').textContent = robot.name || '—';
  document.getElementById('info-status').textContent = statusMap[status] || status;
  document.getElementById('info-phase').textContent = robot.phase || '—';
  document.getElementById('info-battery').textContent = pct ? `${pct}%` : '—';
  document.getElementById('info-bin').textContent = robot.bin_full ? 'Ja ⚠' : 'Nein';
  document.getElementById('info-connected').textContent = robot.connected ? 'Ja' : 'Nein';
}

async function loadRobotStatus() {
  try {
    const r = await api('GET', '/robot');
    state.robot = r;
    updateHeaderStatus(r);
  } catch (e) {
    console.warn('Robot status:', e.message);
  }
}

// ============================================================
// SSE — live robot state
// ============================================================

function connectSSE() {
  if (state.sseSource) return;
  const es = new EventSource(BASE + '/api/robot/stream');
  state.sseSource = es;

  es.onmessage = (ev) => {
    try {
      const data = JSON.parse(ev.data);
      state.robot = { ...state.robot, ...data };
      updateHeaderStatus(state.robot);
    } catch {}
  };

  es.onerror = () => {
    es.close();
    state.sseSource = null;
    // Reconnect after 5 s
    setTimeout(connectSSE, 5000);
  };
}

// ============================================================
// Robot commands
// ============================================================

async function command(cmd) {
  try {
    await api('POST', '/robot/command', { command: cmd });
    toast(`Befehl gesendet: ${cmd}`, 'success');
  } catch (e) {
    toast(`Fehler: ${e.message}`, 'error');
  }
}

async function cleanSelected() {
  if (state.selectedRooms.size === 0) {
    toast('Keine Räume ausgewählt', 'warning');
    return;
  }
  try {
    await api('POST', '/robot/clean', { region_ids: [...state.selectedRooms] });
    toast(`Reinigung gestartet (${state.selectedRooms.size} Räume)`, 'success');
  } catch (e) {
    toast(`Fehler: ${e.message}`, 'error');
  }
}

// ============================================================
// Maps
// ============================================================

async function loadMaps() {
  try {
    const maps = await api('GET', '/maps');
    state.maps = maps || [];
    const sel = document.getElementById('map-select');
    sel.innerHTML = '<option value="">Karte wählen…</option>';
    for (const m of state.maps) {
      const opt = document.createElement('option');
      opt.value = m.pmap_id;
      opt.textContent = `${m.pmap_id} (${formatDate(m.imported_at)})`;
      sel.appendChild(opt);
    }
    // Auto-select first map
    if (state.maps.length > 0 && !state.currentMapId) {
      sel.value = state.maps[0].pmap_id;
      await selectMap(state.maps[0].pmap_id);
    }
  } catch (e) {
    toast(`Karten laden: ${e.message}`, 'error');
  }
}

async function selectMap(id) {
  if (!id) return;
  state.currentMapId = id;
  await Promise.all([loadMapImage(id), loadRooms()]);
}

async function loadMapImage(id) {
  const hint = document.getElementById('canvas-hint');
  hint.textContent = 'Karte wird geladen…';
  hint.classList.remove('hidden');

  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      state.mapImage = img;
      hint.classList.add('hidden');
      renderCanvas();
      resolve();
    };
    img.onerror = () => {
      hint.textContent = 'Karte nicht verfügbar';
      resolve();
    };
    img.src = `${BASE}/api/maps/${id}/image?t=${Date.now()}`;
  });
}

async function loadMap() {
  if (state.currentMapId) {
    await loadMapImage(state.currentMapId);
    await loadRooms();
  } else {
    await loadMaps();
  }
}

// ============================================================
// Rooms
// ============================================================

async function loadRooms() {
  try {
    const rooms = await api('GET', '/rooms');
    state.rooms = rooms || [];
    renderRoomListMini();
    renderRoomGrid();
    renderCanvas();
  } catch (e) {
    console.warn('Rooms:', e.message);
  }
}

function renderRoomListMini() {
  const list = document.getElementById('room-list-mini');
  const count = document.getElementById('room-count');
  count.textContent = `${state.rooms.length} Räume`;
  list.innerHTML = '';

  state.rooms.forEach((room, i) => {
    const color = roomColor(room, i);
    const item = document.createElement('div');
    item.className = 'room-item-mini' + (state.selectedRooms.has(room.region_id) ? ' selected' : '');
    item.dataset.id = room.region_id;

    item.innerHTML = `
      <input type="checkbox" class="room-check" ${state.selectedRooms.has(room.region_id) ? 'checked' : ''}>
      <span class="room-swatch" style="background:${color}"></span>
      <span class="room-label-mini">${escHtml(room.name || room.region_id)}</span>
    `;

    item.addEventListener('click', (e) => {
      if (e.target.type === 'checkbox') return;
      toggleRoomSelection(room.region_id);
    });
    item.querySelector('.room-check').addEventListener('change', () => {
      toggleRoomSelection(room.region_id);
    });

    list.appendChild(item);
  });

  updateSelectionUI();
}

function renderRoomGrid() {
  const grid = document.getElementById('room-grid');
  if (!grid) return;
  grid.innerHTML = '';

  if (state.rooms.length === 0) {
    grid.innerHTML = '<p style="color:var(--text-dim);padding:.5rem">Keine Räume gefunden.</p>';
    return;
  }

  state.rooms.forEach((room, i) => {
    const color = roomColor(room, i);
    const card = document.createElement('div');
    card.className = 'room-card';
    card.dataset.id = room.region_id;

    card.innerHTML = `
      <div class="room-card-header">
        <input type="color" class="color-input room-card-swatch" value="${color}" title="Farbe ändern">
        <div class="room-name-wrap">
          <span class="room-name-display" title="Klicken zum Bearbeiten">${escHtml(room.name || room.region_id)}</span>
        </div>
      </div>
      <div class="room-meta">ID: ${escHtml(room.region_id)} · Typ: ${escHtml(room.type || '—')}</div>
      <div class="room-card-actions">
        <button class="btn btn-secondary btn-sm" data-action="rename">Umbenennen</button>
        <button class="btn btn-secondary btn-sm" data-action="select-split">Teilen</button>
      </div>
    `;

    // Inline rename via display span
    const nameDisplay = card.querySelector('.room-name-display');
    nameDisplay.addEventListener('dblclick', () => startRename(card, room));

    // Rename button
    card.querySelector('[data-action="rename"]').addEventListener('click', () => startRename(card, room));

    // Split button
    card.querySelector('[data-action="split"]') // may not exist — use 'select-split'
    card.querySelector('[data-action="select-split"]').addEventListener('click', () => {
      switchTab('karte');
      setTool('split');
      state.splitRoomId = room.region_id;
      toast(`Teile Raum: ${room.name}. Klicken Sie zwei Punkte.`);
    });

    // Color picker
    card.querySelector('.color-input').addEventListener('change', async (e) => {
      await updateRoom(room.region_id, { color: e.target.value });
    });

    grid.appendChild(card);
  });
}

function startRename(card, room) {
  const display = card.querySelector('.room-name-display');
  const wrap    = card.querySelector('.room-name-wrap');
  const input   = document.createElement('input');
  input.type    = 'text';
  input.className = 'room-name-input';
  input.value   = room.name || room.region_id;

  wrap.replaceChild(input, display);
  input.focus();
  input.select();

  async function commit() {
    const newName = input.value.trim();
    if (newName && newName !== room.name) {
      await updateRoom(room.region_id, { name: newName });
    }
    wrap.replaceChild(display, input);
    display.textContent = room.name || room.region_id;
  }

  input.addEventListener('blur', commit);
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); input.blur(); }
    if (e.key === 'Escape') { wrap.replaceChild(display, input); }
  });
}

async function updateRoom(id, patch) {
  try {
    await api('PUT', `/rooms/${id}`, patch);
    const room = state.rooms.find(r => r.region_id === id);
    if (room) Object.assign(room, patch);
    renderRoomListMini();
    renderRoomGrid();
    renderCanvas();
    toast('Raum aktualisiert', 'success');
  } catch (e) {
    toast(`Fehler: ${e.message}`, 'error');
  }
}

// ============================================================
// Room selection
// ============================================================

function toggleRoomSelection(id) {
  if (state.selectedRooms.has(id)) {
    state.selectedRooms.delete(id);
  } else {
    state.selectedRooms.add(id);
  }
  renderRoomListMini();
  renderCanvas();
  updateSelectionUI();
}

function selectAllRooms() {
  state.rooms.forEach(r => state.selectedRooms.add(r.region_id));
  renderRoomListMini();
  renderCanvas();
  updateSelectionUI();
}

function clearSelection() {
  state.selectedRooms.clear();
  renderRoomListMini();
  renderCanvas();
  updateSelectionUI();
}

function updateSelectionUI() {
  const n = state.selectedRooms.size;
  document.getElementById('btn-merge-mini').disabled  = n < 2;
  document.getElementById('btn-clean-rooms').disabled = n === 0;

  const hint = document.getElementById('fav-hint');
  if (hint) hint.textContent = n > 0
    ? `${n} Raum/Räume ausgewählt.`
    : 'Wählen Sie zuerst Räume auf der Karte aus.';
}

// ============================================================
// Merge rooms
// ============================================================

function openMergeDialog(event) {
  if (state.selectedRooms.size < 2) {
    toast('Mindestens 2 Räume auswählen', 'warning');
    return;
  }
  const names = [...state.selectedRooms].map(id => {
    const r = state.rooms.find(x => x.region_id === id);
    return r ? r.name || id : id;
  });
  document.getElementById('merge-rooms-preview').textContent = `Zusammenführen: ${names.join(', ')}`;
  document.getElementById('merge-name').value = names[0] || '';
  document.getElementById('merge-modal').style.display = 'flex';
}

function closeMergeDialog(event) {
  if (event && event.target !== document.getElementById('merge-modal')) return;
  document.getElementById('merge-modal').style.display = 'none';
}

async function confirmMerge() {
  const newName = document.getElementById('merge-name').value.trim();
  if (!newName) { toast('Bitte einen Namen eingeben', 'warning'); return; }

  try {
    await api('POST', '/rooms/merge', {
      region_ids: [...state.selectedRooms],
      new_name: newName,
    });
    state.selectedRooms.clear();
    document.getElementById('merge-modal').style.display = 'none';
    toast(`Räume zusammengeführt als "${newName}"`, 'success');
    await loadRooms();
  } catch (e) {
    toast(`Fehler: ${e.message}`, 'error');
  }
}

// ============================================================
// Canvas rendering
// ============================================================

function getCanvas() { return document.getElementById('map-canvas'); }

function resizeCanvas() {
  const canvas = getCanvas();
  const wrap   = document.getElementById('canvas-wrap');
  if (!state.mapImage) return;

  const maxW = wrap.clientWidth || 600;
  const scale = Math.min(1, maxW / state.mapImage.width);
  canvas.width  = Math.round(state.mapImage.width  * scale);
  canvas.height = Math.round(state.mapImage.height * scale);
  state.canvasScale = scale;
}

function renderCanvas() {
  const canvas = getCanvas();
  if (!canvas) return;

  resizeCanvas();
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  // Background map image
  if (state.mapImage) {
    ctx.drawImage(state.mapImage, 0, 0, canvas.width, canvas.height);
  } else {
    ctx.fillStyle = '#0d0d1a';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }

  const scale = state.canvasScale;

  // Draw room polygons
  state.rooms.forEach((room, i) => {
    if (!room.polygon || room.polygon.length < 3) return;

    const color  = roomColor(room, i);
    const sel    = state.selectedRooms.has(room.region_id);
    const alpha  = sel ? 0.55 : 0.3;
    const fill   = hexToRgba(color, alpha);
    const stroke = sel ? '#fff' : color;

    ctx.beginPath();
    room.polygon.forEach(([x, y], j) => {
      const cx = x * scale, cy = y * scale;
      j === 0 ? ctx.moveTo(cx, cy) : ctx.lineTo(cx, cy);
    });
    ctx.closePath();

    ctx.fillStyle = fill;
    ctx.fill();

    ctx.strokeStyle = stroke;
    ctx.lineWidth = sel ? 2 : 1;
    ctx.stroke();

    // Label
    const cx = room.polygon.reduce((s, p) => s + p[0], 0) / room.polygon.length * scale;
    const cy = room.polygon.reduce((s, p) => s + p[1], 0) / room.polygon.length * scale;
    const label = room.name || room.region_id;

    ctx.font = `bold ${sel ? 13 : 11}px -apple-system,sans-serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';

    // Shadow for readability
    ctx.shadowColor = 'rgba(0,0,0,.8)';
    ctx.shadowBlur  = 4;
    ctx.fillStyle   = '#fff';
    ctx.fillText(label, cx, cy);
    ctx.shadowBlur  = 0;
  });

  // Split line preview
  if (state.currentTool === 'split') {
    drawSplitPreview(ctx);
  }
}

function drawSplitPreview(ctx) {
  const pts = state.splitPoints;
  if (pts.length === 0) return;

  ctx.strokeStyle = '#e94560';
  ctx.lineWidth   = 2;
  ctx.setLineDash([6, 3]);
  ctx.beginPath();
  ctx.moveTo(pts[0].x, pts[0].y);
  if (pts.length > 1) ctx.lineTo(pts[1].x, pts[1].y);
  ctx.stroke();
  ctx.setLineDash([]);

  for (const p of pts) {
    ctx.beginPath();
    ctx.arc(p.x, p.y, 5, 0, Math.PI * 2);
    ctx.fillStyle = '#e94560';
    ctx.fill();
  }
}

// ============================================================
// Canvas interaction — click / hit test
// ============================================================

function canvasPoint(e) {
  const canvas = getCanvas();
  const rect   = canvas.getBoundingClientRect();
  return {
    x: (e.clientX - rect.left) * (canvas.width  / rect.width),
    y: (e.clientY - rect.top)  * (canvas.height / rect.height),
  };
}

function pointInPolygon(px, py, polygon, scale) {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const xi = polygon[i][0] * scale, yi = polygon[i][1] * scale;
    const xj = polygon[j][0] * scale, yj = polygon[j][1] * scale;
    const intersect = ((yi > py) !== (yj > py)) &&
      (px < (xj - xi) * (py - yi) / (yj - yi) + xi);
    if (intersect) inside = !inside;
  }
  return inside;
}

function hitTestRooms(pt) {
  for (let i = state.rooms.length - 1; i >= 0; i--) {
    const room = state.rooms[i];
    if (!room.polygon) continue;
    if (pointInPolygon(pt.x, pt.y, room.polygon, state.canvasScale)) {
      return room;
    }
  }
  return null;
}

function onCanvasClick(e) {
  const pt = canvasPoint(e);

  if (state.currentTool === 'select') {
    const room = hitTestRooms(pt);
    if (room) {
      if (e.shiftKey || e.ctrlKey || e.metaKey) {
        toggleRoomSelection(room.region_id);
      } else {
        // Single select
        state.selectedRooms.clear();
        state.selectedRooms.add(room.region_id);
        renderRoomListMini();
        renderCanvas();
        updateSelectionUI();
      }
    } else if (!e.shiftKey) {
      clearSelection();
    }
  } else if (state.currentTool === 'split') {
    state.splitPoints.push(pt);
    renderCanvas();
    if (state.splitPoints.length >= 2) {
      document.getElementById('btn-split-confirm').disabled = false;
    }
  }
}

// ============================================================
// Tool mode
// ============================================================

function setTool(name) {
  state.currentTool = name;
  state.splitPoints = [];

  document.getElementById('tool-select').classList.toggle('active', name === 'select');
  document.getElementById('tool-split').classList.toggle('active',  name === 'split');

  const splitControls = document.getElementById('split-controls');
  splitControls.style.display = name === 'split' ? 'flex' : 'none';
  if (name === 'split') {
    document.getElementById('btn-split-confirm').disabled = true;
  }

  renderCanvas();
}

async function confirmSplit() {
  if (state.splitPoints.length < 2) return;

  // Find which room contains the split line midpoint, or use state.splitRoomId
  const mid = {
    x: (state.splitPoints[0].x + state.splitPoints[1].x) / 2,
    y: (state.splitPoints[0].y + state.splitPoints[1].y) / 2,
  };

  let room = state.splitRoomId
    ? state.rooms.find(r => r.region_id === state.splitRoomId)
    : hitTestRooms(mid);

  if (!room) {
    // Try to find from either endpoint
    room = hitTestRooms(state.splitPoints[0]) || hitTestRooms(state.splitPoints[1]);
  }

  if (!room) {
    toast('Kein Raum für Trennlinie gefunden', 'warning');
    return;
  }

  // Convert canvas coords back to map coords
  const s = state.canvasScale;
  const line = state.splitPoints.map(p => [p.x / s, p.y / s]);

  try {
    await api('POST', '/rooms/split', { room_id: room.region_id, split_line: line });
    toast(`Raum "${room.name}" geteilt`, 'success');
    state.splitRoomId = null;
    setTool('select');
    await loadRooms();
  } catch (err) {
    toast(`Fehler: ${err.message}`, 'error');
  }
}

function cancelSplit() {
  state.splitRoomId = null;
  setTool('select');
}

// ============================================================
// Favorites
// ============================================================

async function loadFavorites() {
  try {
    const favs = await api('GET', '/favorites');
    state.favorites = favs || [];
    renderFavorites();
  } catch (e) {
    console.warn('Favorites:', e.message);
  }
}

function renderFavorites() {
  const list = document.getElementById('favorites-list');
  list.innerHTML = '';

  if (state.favorites.length === 0) {
    list.innerHTML = '<p style="color:var(--text-dim)">Keine Favoriten vorhanden.</p>';
    return;
  }

  state.favorites.forEach(fav => {
    const card = document.createElement('div');
    card.className = 'fav-card';

    const rooms = (fav.region_ids || []).map(id => {
      const r = state.rooms.find(x => x.region_id === id);
      return r ? r.name || id : id;
    }).join(', ');

    card.innerHTML = `
      <div class="fav-card-header">
        <span class="fav-name">${escHtml(fav.name)}</span>
        <div class="fav-actions">
          <button class="btn btn-primary btn-sm" title="Starten">▶ Starten</button>
          <button class="btn btn-danger btn-sm" title="Löschen">✕</button>
        </div>
      </div>
      <div class="fav-rooms">${rooms || 'Keine Räume'}</div>
    `;

    card.querySelector('.btn-primary').addEventListener('click', async () => {
      try {
        await api('POST', '/robot/clean', { region_ids: fav.region_ids || [] });
        toast(`Favorit "${fav.name}" gestartet`, 'success');
      } catch (e) { toast(e.message, 'error'); }
    });

    card.querySelector('.btn-danger').addEventListener('click', async () => {
      if (!confirm(`Favorit "${fav.name}" löschen?`)) return;
      try {
        await api('DELETE', `/favorites/${fav.id}`);
        toast('Favorit gelöscht', 'success');
        await loadFavorites();
      } catch (e) { toast(e.message, 'error'); }
    });

    list.appendChild(card);
  });
}

async function createFavorite() {
  const name = document.getElementById('fav-name').value.trim();
  if (!name) { toast('Bitte einen Namen eingeben', 'warning'); return; }
  if (state.selectedRooms.size === 0) { toast('Keine Räume ausgewählt', 'warning'); return; }

  try {
    await api('POST', '/favorites', {
      name,
      region_ids: [...state.selectedRooms],
    });
    document.getElementById('fav-name').value = '';
    toast(`Favorit "${name}" erstellt`, 'success');
    await loadFavorites();
  } catch (e) {
    toast(`Fehler: ${e.message}`, 'error');
  }
}

// ============================================================
// Missions
// ============================================================

async function loadMissions() {
  const tbody = document.getElementById('missions-tbody');
  try {
    const missions = await api('GET', '/missions');
    state.missions = missions || [];

    if (state.missions.length === 0) {
      tbody.innerHTML = '<tr><td colspan="5" class="table-empty">Keine Missionen vorhanden.</td></tr>';
      return;
    }

    tbody.innerHTML = state.missions.map(m => `
      <tr>
        <td>${formatDate(m.start_time || m.timestamp)}</td>
        <td>${formatDuration(m.duration)}</td>
        <td>${m.area ? `${m.area} m²` : '—'}</td>
        <td>${m.status || '—'}</td>
        <td>${m.error || '—'}</td>
      </tr>
    `).join('');
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="5" class="table-empty">Fehler: ${escHtml(e.message)}</td></tr>`;
  }
}

// ============================================================
// Cloud import
// ============================================================

async function startImport(event) {
  event.preventDefault();

  const email    = document.getElementById('import-email').value.trim();
  const password = document.getElementById('import-password').value;
  const ip       = document.getElementById('import-ip').value.trim();

  const statusBox  = document.getElementById('import-status');
  const statusText = document.getElementById('import-status-text');
  const progress   = document.getElementById('import-progress');
  const btn        = document.getElementById('btn-import');

  statusBox.style.display = 'block';
  statusText.textContent  = 'Import wird gestartet…';
  progress.style.width    = '10%';
  btn.disabled            = true;

  try {
    await api('POST', '/cloud/import', { email, password, robot_ip: ip });
    statusText.textContent = 'Import läuft…';
    progress.style.width   = '30%';

    // Poll status
    if (state.importPollingTimer) clearInterval(state.importPollingTimer);
    let dots = 0;
    state.importPollingTimer = setInterval(async () => {
      try {
        const s = await api('GET', '/cloud/status');
        dots = (dots + 1) % 4;
        const dotStr = '.'.repeat(dots + 1);

        if (s.status === 'done') {
          clearInterval(state.importPollingTimer);
          progress.style.width   = '100%';
          statusText.textContent = 'Import abgeschlossen!';
          btn.disabled           = false;
          toast('Import erfolgreich', 'success');
          await loadMaps();
          await loadRooms();
        } else if (s.status === 'error') {
          clearInterval(state.importPollingTimer);
          progress.style.width   = '100%';
          progress.style.background = 'var(--danger)';
          statusText.textContent = `Fehler: ${s.error || 'Unbekannter Fehler'}`;
          btn.disabled           = false;
          toast(`Import-Fehler: ${s.error}`, 'error');
        } else if (s.status === 'running') {
          statusText.textContent = `Import läuft${dotStr}`;
          const pct = Math.min(90, 30 + dots * 15);
          progress.style.width   = `${pct}%`;
        }
      } catch {}
    }, 2000);
  } catch (e) {
    statusText.textContent = `Fehler: ${e.message}`;
    progress.style.background = 'var(--danger)';
    progress.style.width      = '100%';
    btn.disabled              = false;
    toast(`Fehler: ${e.message}`, 'error');
  }
}

// ============================================================
// Import from Roomba+ (HA)
// ============================================================

async function startHaImport() {
  const btn = document.getElementById('btn-import-ha');
  const status = document.getElementById('ha-import-status');
  btn.disabled = true;
  status.textContent = 'Importiere von Roomba+…';

  try {
    const result = await api('POST', '/cloud/import-from-ha');
    status.textContent = `Importiert: ${result.rooms} Räume, ${result.zones} Zonen, ${result.favorites} Favoriten (Karte: ${result.map_name})`;
    status.style.color = 'var(--success, green)';
    toast('Roomba+ Import erfolgreich', 'success');
    await loadMaps();
    await loadRooms();
  } catch (e) {
    status.textContent = `Fehler: ${e.message}`;
    status.style.color = 'var(--danger, red)';
    toast(`Import-Fehler: ${e.message}`, 'error');
  } finally {
    btn.disabled = false;
  }
}

// ============================================================
// Helpers
// ============================================================

function escHtml(str) {
  return String(str ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// ============================================================
// Init
// ============================================================

async function init() {
  // Wire up canvas
  const canvas = getCanvas();
  canvas.addEventListener('click', onCanvasClick);

  // Initial data load
  await loadRobotStatus();
  await loadMaps();

  // SSE
  connectSSE();

  // Keyboard shortcut: Escape to cancel split
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && state.currentTool === 'split') cancelSplit();
  });

  // Close merge modal on Escape
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      document.getElementById('merge-modal').style.display = 'none';
    }
  });

  // Refresh robot status every 30 s as fallback
  setInterval(loadRobotStatus, 30000);
}

// ============================================================
// Public API (attached to window for inline event handlers)
// ============================================================

window.App = {
  switchTab,
  command,
  cleanSelected,
  loadMap,
  selectMap,
  loadRooms,
  setTool,
  confirmSplit,
  cancelSplit,
  selectAllRooms,
  clearSelection,
  toggleRoomSelection,
  openMergeDialog,
  closeMergeDialog,
  confirmMerge,
  createFavorite,
  loadFavorites,
  loadMissions,
  startImport,
  startHaImport,
};

// Boot
document.addEventListener('DOMContentLoaded', init);
