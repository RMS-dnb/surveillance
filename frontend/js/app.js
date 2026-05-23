'use strict';

const socket = io({ transports: ['websocket', 'polling'] });

/* ═══ STATE ═══ */
const S = {
    cameras: {},          // cam_id → status object
    allArmed: true,
    alertCount: 0,
    modalCamId: null,
};

/* ═══ SOCKET ═══ */
socket.on('connect', () => { setOnline(true); log('Connected'); });
socket.on('disconnect', () => { setOnline(false); log('Disconnected', 'error'); });

socket.on('cameras_init', cams => {
    cams.forEach(c => { S.cameras[c.id] = c; });
    renderDashboard();
    updateFilters();
    log(`Loaded ${cams.length} camera(s)`);
});

socket.on('alert', d => onAlert(d));
socket.on('camera_state', d => {
    if (S.cameras[d.cam_id]) {
        if (d.armed     !== undefined) S.cameras[d.cam_id].armed      = d.armed;
        if (d.nv_enabled !== undefined) S.cameras[d.cam_id].nv_enabled = d.nv_enabled;
    }
    renderDashboard();
});

socket.on('nv_state', d => {
    if (S.cameras[d.cam_id]) {
        S.cameras[d.cam_id].nv_enabled = d.enabled;
        const btn = el(`nv-btn-${d.cam_id}`);
        if (btn) btn.classList.toggle('active', d.enabled);
    }
});

/* ═══ CLOCK ═══ */
setInterval(() => {
    el('clock').textContent = new Date().toLocaleTimeString('en-GB');
}, 1000);

/* ═══ POLLING ═══ */
async function poll() {
    try {
        const cams = await api('/api/cameras');
        cams.forEach(c => { S.cameras[c.id] = c; });

        // Update tiles without full re-render (just data)
        cams.forEach(c => updateTile(c));
        updateSummary(cams);

        // Alert count
        const totalAlerts = cams.reduce((n, c) => n, 0);
        const aCount = await api('/api/alerts?limit=1');
        if (aCount) {
            // crude count from endpoint
        }

        // Update topbar
        el('topCams').textContent = cams.length;

    } catch (_) {}
}
setInterval(poll, 1500);

/* ═══ DASHBOARD RENDER ═══ */
function renderDashboard() {
    const grid = el('camGrid');
    const cams = Object.values(S.cameras);

    if (!cams.length) {
        grid.innerHTML = '<div class="empty">No cameras connected</div>';
        return;
    }

    // Build tiles
    grid.innerHTML = cams.map(c => camTileHTML(c)).join('');
    updateSummary(cams);
    el('summaryRow').style.display = '';
    el('camCount').textContent = cams.length;
    el('topCams').textContent  = cams.length;
}

function camTileHTML(c) {
    const lv        = c.threat?.level ?? 0;
    const armed     = c.armed;
    const recording = c.recording;
    const nvOn      = c.nv_enabled ?? false;
    const online    = c.status === 'running';
    const tileClass = lv >= 4 ? 'cam-tile threat-critical' : lv >= 3 ? 'cam-tile threat-high' : 'cam-tile';

    return `
    <div class="${tileClass}" id="tile-${c.id}" onclick="openCamModal('${c.id}')">
        <div class="tile-video">
            <img src="/video/${c.id}"
                 onerror="this.style.opacity='.2'"
                 loading="lazy"
                 alt="${esc(c.name)}">
            ${recording ? `<div class="tile-rec"><span class="v-rec-dot"></span> REC</div>` : ''}
            <div class="tile-threat lv${lv}" id="tile-threat-${c.id}">${c.threat?.name ?? 'SAFE'}</div>
        </div>
        <div class="tile-footer">
            <span class="tile-status ${online ? 'online' : c.status === 'error' ? 'error' : ''}"></span>
            <div class="tile-info">
                <div class="tile-name">${esc(c.name)}</div>
                <div class="tile-meta">${esc(c.location || c.id)} · ${c.fps?.toFixed(0) ?? 0}fps</div>
            </div>
            <div class="tile-actions" onclick="event.stopPropagation()">
                <button class="tile-btn ${recording ? 'active' : ''}"
                        onclick="quickRec('${c.id}', ${recording})"
                        title="${recording ? 'Stop recording' : 'Record'}">
                    ${recording ? '⏹' : '⏺'}
                </button>
                <button class="tile-btn" onclick="quickSnap('${c.id}')" title="Snapshot">📷</button>
                <button class="tile-btn ${nvOn ? 'active' : ''}"
                        onclick="toggleNV('${c.id}')"
                        title="Night Vision"
                        id="nv-btn-${c.id}">
                    🌙
                </button>
                <button class="tile-btn ${!armed ? 'active' : ''}"
                        onclick="quickArm('${c.id}', ${armed})"
                        title="${armed ? 'Disarm' : 'Arm'}">
                    ${armed ? '🔒' : '🔓'}
                </button>
            </div>
        </div>
    </div>`;
}

function updateTile(c) {
    const tile = el(`tile-${c.id}`);
    if (!tile) { renderDashboard(); return; }

    // Update threat chip
    const chip = el(`tile-threat-${c.id}`);
    if (chip) {
        chip.textContent  = c.threat?.name ?? 'SAFE';
        chip.className    = `tile-threat lv${c.threat?.level ?? 0}`;
    }

    // Update tile class
    const lv = c.threat?.level ?? 0;
    tile.className = lv >= 4 ? 'cam-tile threat-critical'
                  : lv >= 3 ? 'cam-tile threat-high'
                  : 'cam-tile';

    // Update NV button state without full re-render
    const nvBtn = el(`nv-btn-${c.id}`);
    if (nvBtn) nvBtn.classList.toggle('active', c.nv_enabled ?? false);
}

function updateSummary(cams) {
    const online    = cams.filter(c => c.status === 'running').length;
    const armed     = cams.filter(c => c.armed).length;
    const recording = cams.filter(c => c.recording).length;
    const threats   = cams.filter(c => (c.threat?.level ?? 0) >= 2).length;
    const storageMb = cams.reduce((s, c) => s + (c.storage?.used_mb ?? 0), 0);

    el('sumOnline').textContent    = online;
    el('sumArmed').textContent     = armed;
    el('sumRecording').textContent = recording;
    el('sumThreats').textContent   = threats;
    el('sumAlerts').textContent    = S.alertCount;
    el('sumStorage').textContent   = storageMb.toFixed(0) + ' MB';

    el('sumThreats').style.color   = threats > 0 ? 'var(--red)' : '';
    el('sumRecording').style.color = recording > 0 ? 'var(--red)' : '';

    // Global arm state
    const allArmed = cams.length > 0 && cams.every(c => c.armed);
    el('globalArmBtn').textContent  = allArmed ? '🔒 ALL ARMED' : '🔓 DISARMED';
    el('globalArmBtn').className    = 'arm-btn ' + (allArmed ? 'armed' : 'disarmed');
}

/* ═══ CAMERA MODAL ═══ */
function openCamModal(camId) {
    S.modalCamId = camId;
    const c = S.cameras[camId];
    if (!c) return;

    el('camModal').style.display = 'flex';
    el('modalTitle').textContent = `${c.name}  —  ${c.location || camId}`;
    el('modalFeed').src = `/video/${camId}`;

    const lv = c.threat?.level ?? 0;
    const mt = el('modalThreat');
    mt.textContent  = c.threat?.name ?? 'SAFE';
    mt.className    = `v-threat lv${lv}`;

    el('modalRec').style.display    = c.recording ? 'flex' : 'none';
    el('modalArmBtn').textContent   = c.armed ? '🔒 Disarm' : '🔓 Arm';

    renderModalInfo(c);
}

function renderModalInfo(c) {
    const lv = c.threat?.level ?? 0;
    el('modalInfo').innerHTML = [
        `Status:   ${c.status}`,
        `Armed:    ${c.armed ? 'Yes' : 'No'}`,
        `Night Vision: ${c.nv_enabled ? 'ON' : 'Off'}`,
        `FPS:      ${c.fps?.toFixed(1) ?? 0}`,
        `Motion:   ${c.motion ? 'ACTIVE' : 'None'} (${c.motion_dur ?? 0}s)`,
        `Threat:   Level ${lv} — ${c.threat?.name ?? 'None'}`,
        c.threat?.reasons?.length ? `Reasons:  ${c.threat.reasons.join(', ')}` : '',
        `Storage:  ${c.storage?.used_mb ?? 0} MB used`,
        `Uptime:   ${formatUptime(c.uptime_s ?? 0)}`,
        `Errors:   ${c.error_count ?? 0}  Reconnects: ${c.reconnects ?? 0}`,
    ].filter(Boolean).join('\n');
}

async function modalAction(action) {
    const id = S.modalCamId;
    if (!id) return;
    const c = S.cameras[id];

    try {
        if (action === 'rec_start') {
            await api(`/api/cameras/${id}/record/start`, 'POST');
            toast('⏺ Recording', c?.name, 'warning');
        } else if (action === 'rec_stop') {
            const d = await api(`/api/cameras/${id}/record/stop`, 'POST');
            toast('⏹ Saved', d?.filename || '', 'success');
            loadRecordings();
        } else if (action === 'snapshot') {
            await api(`/api/cameras/${id}/snapshot`, 'POST');
            toast('📷 Snapshot', 'Saved', 'success');
        } else if (action === 'arm_toggle') {
            const armed = c?.armed;
            await api(`/api/cameras/${id}/${armed ? 'disarm' : 'arm'}`, 'POST');
            toast(armed ? '🔓 Disarmed' : '🔒 Armed', c?.name, 'success');
        }
    } catch { toast('Error', 'Action failed', 'error'); }
}

function closeCamModal(e) {
    if (e && e.target !== el('camModal')) return;
    el('camModal').style.display = 'none';
    el('modalFeed').src = '';
    S.modalCamId = null;
}

/* ═══ TILE QUICK ACTIONS ═══ */
async function quickRec(id, isRecording) {
    try {
        if (isRecording) {
            await api(`/api/cameras/${id}/record/stop`, 'POST');
            toast('⏹ Stopped', '', 'success');
        } else {
            await api(`/api/cameras/${id}/record/start`, 'POST');
            toast('⏺ Recording', S.cameras[id]?.name, 'warning');
        }
    } catch { toast('Error', 'Failed', 'error'); }
}

async function quickSnap(id) {
    try {
        await api(`/api/cameras/${id}/snapshot`, 'POST');
        toast('📷 Snapshot', 'Saved', 'success');
    } catch {}
}

async function quickArm(id, isArmed) {
    try {
        await api(`/api/cameras/${id}/${isArmed ? 'disarm' : 'arm'}`, 'POST');
        toast(isArmed ? '🔓 Disarmed' : '🔒 Armed', S.cameras[id]?.name, 'success');
    } catch {}
}

/* ═══ NIGHT VISION ═══ */
async function toggleNV(camId) {
    try {
        const cam     = S.cameras[camId];
        const turning = cam?.nv_enabled ? 'disable' : 'enable';
        const data    = await api(`/api/cameras/${camId}/nightvision/${turning}`, 'POST');

        const nowOn = turning === 'enable';
        if (S.cameras[camId]) S.cameras[camId].nv_enabled = nowOn;

        const btn = el(`nv-btn-${camId}`);
        if (btn) btn.classList.toggle('active', nowOn);

        toast(
            nowOn ? '🌙 Night Vision ON' : '☀️ Night Vision OFF',
            S.cameras[camId]?.name || camId,
            nowOn ? 'success' : 'warning'
        );
    } catch {
        toast('Error', 'Could not toggle night vision', 'error');
    }
}

/* ═══ GLOBAL ARM ═══ */
async function toggleAllArm() {
    const cams   = Object.values(S.cameras);
    const allArmed = cams.length > 0 && cams.every(c => c.armed);
    try {
        await api(allArmed ? '/api/disarm_all' : '/api/arm_all', 'POST');
        toast(allArmed ? '🔓 All Disarmed' : '🔒 All Armed', '', allArmed ? 'success' : 'warning');
        log(allArmed ? 'All cameras DISARMED' : 'All cameras ARMED', 'warning');
    } catch { toast('Error', 'Failed', 'error'); }
}

/* ═══ MANAGE CAMERAS ═══ */
async function loadCameraManage() {
    const list = el('camManageList');
    const cams = Object.values(S.cameras);
    if (!cams.length) { list.innerHTML = '<div class="empty">No cameras</div>'; return; }

    list.innerHTML = cams.map(c => `
        <div class="cam-row">
            <span class="cam-row-icon">📷</span>
            <div class="cam-row-info">
                <div class="cam-row-name">${esc(c.name)}</div>
                <div class="cam-row-meta">
                    ${esc(c.id)}  ·  ${esc(c.location || '—')}  ·
                    ${c.status}  ·  ${c.fps?.toFixed(0) ?? 0}fps  ·
                    ${c.armed ? '🔒 Armed' : '🔓 Disarmed'}  ·
                    ${c.nv_enabled ? '🌙 NV On' : 'NV Off'}
                </div>
            </div>
            <div class="cam-row-actions">
                <button class="btn btn-outline btn-sm" onclick="quickArm('${c.id}', ${c.armed})">
                    ${c.armed ? '🔓' : '🔒'}
                </button>
                <button class="btn btn-outline btn-sm" onclick="toggleNV('${c.id}')" title="Night Vision">🌙</button>
                <button class="btn btn-outline btn-sm" onclick="openCamModal('${c.id}')">Open</button>
                <button class="btn btn-danger btn-sm" onclick="deleteCamera('${c.id}')">Remove</button>
            </div>
        </div>`).join('');
}

function showAddCamera() {
    el('addCamForm').style.display = '';
    el('fcId').focus();
}

function hideAddCamera() { el('addCamForm').style.display = 'none'; }

async function submitAddCamera() {
    const data = {
        id:       el('fcId').value.trim() || `cam_${Date.now()}`,
        name:     el('fcName').value.trim() || 'Camera',
        location: el('fcLocation').value.trim(),
        index:    parseInt(el('fcIndex').value || 0),
        source:   el('fcSource').value.trim(),
    };
    if (!data.name) { toast('Error', 'Name required', 'error'); return; }
    try {
        await api('/api/cameras', 'POST', data);
        toast('Camera added', data.name, 'success');
        log(`Camera added: ${data.name}`);
        hideAddCamera();
        await poll();
        renderDashboard();
        loadCameraManage();
        updateFilters();
    } catch (e) { toast('Error', 'Could not add camera', 'error'); }
}

async function deleteCamera(id) {
    if (!confirm(`Remove camera ${id}?`)) return;
    try {
        await api(`/api/cameras/${id}`, 'DELETE');
        delete S.cameras[id];
        toast('Removed', id, 'success');
        renderDashboard();
        loadCameraManage();
        updateFilters();
    } catch {}
}

/* ═══ FILTERS (dropdowns) ═══ */
function updateFilters() {
    const cams = Object.values(S.cameras);
    const opts = '<option value="">All Cameras</option>' +
        cams.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
    const rf = el('recCamFilter');
    const af = el('alertCamFilter');
    if (rf) rf.innerHTML = opts;
    if (af) af.innerHTML = opts;
}

/* ═══ RECORDINGS ═══ */
async function loadRecordings() {
    const grid   = el('recGrid');
    const camId  = el('recCamFilter')?.value || '';
    try {
        const recs = await api(`/api/recordings${camId ? `?cam_id=${camId}` : ''}`);
        if (!recs?.length) { grid.innerHTML = '<div class="empty">No recordings</div>'; return; }
        grid.innerHTML = recs.map(r => `
            <div class="rec-card">
                <div class="rec-thumb">▶</div>
                <div class="rec-body">
                    ${r.cam_id ? `<div class="rec-cam-badge">${esc(r.cam_id)}</div>` : ''}
                    <div class="rec-name" title="${esc(r.filename)}">${esc(r.filename)}</div>
                    <div class="rec-meta">${r.size_mb} MB · ${new Date(r.created).toLocaleString()}</div>
                    <div class="rec-actions">
                        <a class="btn btn-outline btn-sm" href="/api/recordings/${enc(r.filename)}" target="_blank">▶ Play</a>
                        <a class="btn btn-outline btn-sm" href="/api/recordings/${enc(r.filename)}" download>⬇ Save</a>
                        <button class="btn btn-danger btn-sm" onclick="deleteRec('${esc(r.filename)}')">✕</button>
                    </div>
                </div>
            </div>`).join('');
    } catch {}
}

async function deleteRec(name) {
    if (!confirm(`Delete "${name}"?`)) return;
    try { await api(`/api/recordings/${enc(name)}`, 'DELETE'); toast('Deleted', '', 'success'); loadRecordings(); } catch {}
}

/* ═══ ALERTS ═══ */
function onAlert(d) {
    S.alertCount++;
    el('navBadge').textContent   = S.alertCount;
    el('navBadge').style.display = '';
    el('topAlerts').textContent  = S.alertCount;
    el('sumAlerts').textContent  = S.alertCount;

    const camName = S.cameras[d.cam_id]?.name || d.cam_id || '';
    toast(`🚨 ${d.name}`, `${camName}: ${(d.reasons||[]).join(' · ')}`, 'error');
    log(`ALERT [${d.cam_id}] ${d.name}: ${(d.reasons||[]).join(', ')}`, 'error');
    try { el('alertSound')?.play(); } catch {}
}

async function loadAlertsFull() {
    const wrap  = el('alertFullList');
    const camId = el('alertCamFilter')?.value || '';
    try {
        const alerts = await api(`/api/alerts?limit=100${camId ? `&cam_id=${camId}` : ''}`);
        if (!alerts?.length) { wrap.innerHTML = '<div class="empty">No alerts</div>'; return; }
        wrap.innerHTML = alerts.map(a => {
            const camName = S.cameras[a.cam_id]?.name || a.cam_id || '';
            return `<div class="al-item lv${a.threat_level}${a.acknowledged ? ' acked':''}" data-id="${a.id}">
                <span class="al-icon">⚠️</span>
                <div class="al-body">
                    <div class="al-cam">${esc(camName)}</div>
                    <div class="al-title">${esc(a.threat_name)}</div>
                    <div class="al-desc">${esc((a.reasons||[]).join(' · '))}</div>
                </div>
                <span class="al-time">${new Date(a.time_str).toLocaleTimeString()}</span>
                ${a.acknowledged ? '' : `<button class="al-ack" onclick="ackAlert(${a.id},this)">ACK</button>`}
            </div>`;
        }).join('');
    } catch {}
}

async function ackAlert(id, btn) {
    try {
        await api(`/api/alerts/${id}/acknowledge`, 'POST');
        document.querySelector(`.al-item[data-id="${id}"]`)?.classList.add('acked');
        if (btn) btn.remove();
    } catch {}
}

/* ═══ SETTINGS ═══ */
async function loadSettings() {
    try {
        const c = await api('/api/config');
        sv('sContour', c.min_contour_area);
        sv('sConf', c.person_detection_confidence);
        sv('sHrStart', c.restricted_hours_start);
        sv('sHrEnd', c.restricted_hours_end);
        sv('sLoiter', c.loitering_time);
        sv('sCooldown', c.alert_cooldown);
        sv('sPostRec', c.post_record_seconds);
        document.querySelectorAll('.sf-range input').forEach(rangeSync);
    } catch {}
}

async function saveSettings() {
    try {
        await api('/api/config', 'PUT', {
            min_contour_area:            iv('sContour'),
            person_detection_confidence: fv('sConf'),
            restricted_hours_start:      iv('sHrStart'),
            restricted_hours_end:        iv('sHrEnd'),
            loitering_time:              iv('sLoiter'),
            alert_cooldown:              iv('sCooldown'),
            post_record_seconds:         iv('sPostRec'),
        });
        toast('💾 Saved', 'Settings updated', 'success');
        log('Settings saved');
    } catch { toast('Error', 'Save failed', 'error'); }
}

function rangeSync(input) {
    const lbl = el(input.id + '_v');
    if (lbl) lbl.textContent = input.value;
}

/* ═══ NAV ═══ */
function navigate(page, btnEl) {
    document.querySelectorAll('.menu-item').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
    if (btnEl) btnEl.classList.add('active');
    const target = el('page-' + page);
    if (target) target.classList.add('active');
    const titles = { dashboard:'Dashboard', cameras:'Camera Management', recordings:'Recordings', alerts:'Alert History', settings:'Settings' };
    el('pageTitle').textContent = titles[page] || page;
    if (page === 'recordings') loadRecordings();
    if (page === 'alerts')     loadAlertsFull();
    if (page === 'cameras')    loadCameraManage();
    if (page === 'settings')   loadSettings();
    el('sidebar').classList.remove('open');
}

/* ═══ TOASTS ═══ */
function toast(title, msg, type) {
    const t = document.createElement('div');
    t.className = 'toast ' + (type||'');
    t.innerHTML = `<div class="toast-title">${esc(title)}</div>${msg ? `<div class="toast-msg">${esc(msg)}</div>` : ''}`;
    t.onclick = () => t.remove();
    el('toastArea').appendChild(t);
    setTimeout(() => t.remove(), 5200);
}

/* ═══ LOG ═══ */
function log(msg, level) {
    const box = el('logBox');
    const emp = box.querySelector('.log-empty');
    if (emp) emp.remove();
    const d = document.createElement('div');
    d.className = 'log-line ' + (level||'');
    d.innerHTML = `<span class="log-ts">[${new Date().toLocaleTimeString()}]</span>${esc(msg)}`;
    box.prepend(d);
    while (box.children.length > 100) box.removeChild(box.lastChild);
}

/* ═══ STATUS ═══ */
function setOnline(on) {
    el('statusDot').className   = 'status-dot ' + (on ? 'online' : 'offline');
    el('statusLabel').textContent = on ? 'System Online' : 'Offline';
}

/* ═══ HELPERS ═══ */
async function api(url, method, body) {
    const o = { method: method || 'GET' };
    if (body) { o.headers = { 'Content-Type': 'application/json' }; o.body = JSON.stringify(body); }
    const r = await fetch(url, o);
    if (!r.ok) throw new Error(r.status);
    const t = await r.text();
    return t ? JSON.parse(t) : null;
}

function el(id) { return document.getElementById(id); }
function sv(id, v) { const e = el(id); if (e) e.value = v; }
function iv(id) { return parseInt(el(id)?.value || 0); }
function fv(id) { return parseFloat(el(id)?.value || 0); }
function enc(s) { return encodeURIComponent(s); }
function esc(s) { return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }
function formatUptime(s) { const m = Math.floor(s/60); return m > 0 ? `${m}m ${s%60}s` : `${s}s`; }

/* ═══ INIT ═══ */
document.addEventListener('DOMContentLoaded', () => log('Dashboard ready'));