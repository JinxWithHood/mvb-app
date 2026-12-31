/* ============================================================
   Magdeburg Mobil — Live-Netzkarte v2
   - physical tram track network (OSM, incl. Wendeschleifen) as grey base
   - current line routes from the live timetable (HAFAS trip polylines)
   - live vehicles (HAFAS radar) that glide along their real path
   - line focus  (progress of every vehicle + line changes)
   - trip focus  (remaining route highlighted, line changes, stop list)
   Usage: LiveMap.init({ apiBase, onOpenJourney }); LiveMap.show(); LiveMap.hide(); LiveMap.setTheme(t)
   ============================================================ */
(function () {
    'use strict';

    const LEAFLET_JS = 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js';
    const LEAFLET_CSS = 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css';
    const CENTER = [52.1290, 11.6290];
    const POLL_MS = 15000;
    const SHAPES_FAST_MS = 20000;
    const SHAPES_SLOW_MS = 300000;
    const TRIP_TTL_MS = 60000;
    const BLEND_MS = 900;
    const M_LAT = 110540;
    const M_LON = 111320 * Math.cos(52.13 * Math.PI / 180);

    const LiveMap = {};
    let opts = {};
    let L = null;
    let map = null;
    let tileLayer = null;
    let labelLayer = null;
    let theme = 'light';
    let leafletPromise = null;
    let networkLoaded = false;
    let networkData = null;
    let pollTimer = null;
    let shapesTimer = null;
    let rafId = null;
    let visible = false;
    let lastFrame = 0;
    let lastFocusTick = 0;
    let shapesBuilding = false;
    let lastRadarText = '';

    const trackLayers = [];        // {layer, role}
    let lastLines = [];            // last /api/line-shapes result (redraw when the Sparmodus changes)
    let lqRenderer = null;         // one shared canvas for everything in the Sparmodus
    function lineRenderer() {
        if (!lowQ) return {};
        if (!lqRenderer) lqRenderer = L.canvas({ padding: 0.25, tolerance: 6 });
        return { renderer: lqRenderer };
    }
    const lineShapes = new Map();  // key -> {meta, layers:[{layer, role}], sig}
    let stationLayer = null;
    let updateLabelsFn = null;
    const vehicles = new Map();    // id -> state
    const tripCache = new Map();   // id -> {ts, trip, prep}
    const tripLoading = new Map(); // id -> promise
    const filters = { tram: true, bus: true, train: false };
    // "Fahrzeuge" off: only the network (lines, stops, disruptions) stays on the map
    let showVehicles = (() => { try { return localStorage.getItem('map_vehicles') !== 'off'; } catch (e) { return true; } })();
    let focus = null;              // {kind:'line'|'trip', ...}
    let delayMode = false;         // colour vehicles by punctuality
    try { delayMode = localStorage.getItem('map_delay_mode') === '1'; } catch (e) { /* ignore */ }
    let legendSig = '';

    // Low-quality mode: automatically on phones & tablets (fewer frames, no glow, canvas lines)
    function isTouchDevice() {
        const ua = navigator.userAgent || '';
        const iPadOS = navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1;
        return iPadOS || /Android|iPhone|iPad|iPod|Mobile|Silk|Kindle/i.test(ua) ||
            (window.matchMedia && window.matchMedia('(pointer: coarse)').matches && !window.matchMedia('(any-pointer: fine)').matches);
    }
    let qualityPref = 'auto';      // auto | low | high
    try { qualityPref = localStorage.getItem('map_quality') || 'auto'; } catch (e) { /* ignore */ }
    // phones/tablets and weak computers (≤ 4 GB RAM or ≤ 2 CPU cores) start in the Sparmodus
    const autoLow = isTouchDevice() || (navigator.deviceMemory && navigator.deviceMemory <= 4) ||
        (navigator.hardwareConcurrency && navigator.hardwareConcurrency <= 2);
    // Ultra-Kartoffelmodus (long press on "Sparmodus"): no map tiles, no rails, vehicles as dots that
    // only move every few seconds, radar every 30 s – for really weak devices
    let ultraQ = qualityPref === 'ultra';
    let lowQ = ultraQ || qualityPref === 'low' || (qualityPref === 'auto' && autoLow);
    const ULTRA_POLL_MS = 30000;

    // ---------------------------------------------------------
    // Helpers
    // ---------------------------------------------------------
    const $ = (id) => document.getElementById(id);

    function loadLeaflet() {
        if (window.L) return Promise.resolve(window.L);
        if (leafletPromise) return leafletPromise;
        leafletPromise = new Promise((resolve, reject) => {
            const css = document.createElement('link');
            css.rel = 'stylesheet';
            css.href = LEAFLET_CSS;
            document.head.appendChild(css);
            const s = document.createElement('script');
            s.src = LEAFLET_JS;
            s.onload = () => resolve(window.L);
            s.onerror = () => { leafletPromise = null; reject(new Error('Leaflet konnte nicht geladen werden')); };
            document.head.appendChild(s);
        });
        return leafletPromise;
    }

    // Esri Canvas basemaps: free, no API key, calm grey style that makes the line colours pop
    function tileUrl(kind) {
        const style = theme === 'light' ? 'Light' : 'Dark';
        const layer = kind === 'labels' ? 'Reference' : 'Base';
        return `https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_${style}_Gray_${layer}/MapServer/tile/{z}/{y}/{x}`;
    }

    function palette() {
        if (theme === 'jinx') return { casing: '#0e0818', rail: '#4a3d63', stop: '#1f2937', asphalt: '#2a2140', mark: '#ff9bd0' };
        if (theme === 'wings') return { casing: '#07060c', rail: '#1f8a4c', stop: '#0b0a10', asphalt: '#2a2238', mark: '#f0abfc' };
        if (theme === 'dark') return { casing: '#1a2023', rail: '#56616b', stop: '#0f1416', asphalt: '#3a4249', mark: '#e8edf0' };
        return { casing: '#ffffff', rail: '#4b5260', stop: '#1f2937', asphalt: '#5d666e', mark: '#ffffff' };
    }

    function luminance(hex) {
        const h = (hex || '').replace('#', '');
        if (h.length !== 6) return 0;
        const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
        return 0.299 * r + 0.587 * g + 0.114 * b;
    }
    const darkText = (c) => luminance(c) > 180 ? ' dark-text' : '';

    function escapeHtml(str) {
        return String(str == null ? '' : str).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' }[c]));
    }

    // Punctuality colours: late = yellow/red, early = turquoise → blue → dark blue → violet → pink
    const DELAY_SCALE = [
        { min: 6, c: '#dc2626', label: '> +5' },
        { min: 3, c: '#eab308', label: '+3 bis +5', dark: true },
        { min: 0, c: '#16a34a', label: 'pünktlich' },
        { min: -1, c: '#06b6d4', label: '−1', dark: true },
        { min: -2, c: '#2563eb', label: '−2' },
        { min: -3, c: '#1e3a8a', label: '−3' },
        { min: -4, c: '#7c3aed', label: '−4' },
        { min: -Infinity, c: '#ec4899', label: '−5 und früher' },
    ];
    function delayStyle(d) {
        if (d == null || isNaN(d)) return null;
        const step = DELAY_SCALE.find(x => d >= x.min);
        const txt = d > 0 ? `+${d}` : d < 0 ? `−${Math.abs(d)}` : '±0';
        return { c: step.c, dark: !!step.dark, txt };
    }
    // only "interesting" deviations get a badge outside of the punctuality mode
    const delayNotable = (d) => d != null && (d >= 3 || d <= -1);

    function vehicleGroup(type) {
        if (type === 'tram') return 'tram';
        if (type === 'bus' || type === 'sev' || type === 'fernbus') return 'bus';
        return 'train';
    }

    function lineKeyOf(v) {
        const g = vehicleGroup(v.type);
        if (g === 'train' || v.type === 'fernbus') return null; // coaches: no local line route
        return `${g}:${v.short || v.line}`;
    }

    const keyNum = (k) => parseInt(String(k).replace(/^\w+:/, '').replace(/\D/g, ''), 10) || 999;
    const keyShort = (k) => String(k).replace(/^\w+:/, '');

    function setStatus(text, loading) {
        const el = $('mapUpdated');
        if (el) el.textContent = text;
        const ld = $('mapLoading');
        if (ld) ld.hidden = !loading;
        clearTimeout(setStatus.guard);
        // safety net: a loading veil never stays longer than 12 s (it used to stay when a request hung)
        if (loading) setStatus.guard = setTimeout(() => { const l = $('mapLoading'); if (l) l.hidden = true; }, 12000);
    }

    function refreshStatus() {
        if (!lastRadarText) return;
        const soon = disr.items.filter(it => it.starts).length, n = disr.items.length - soon;
        setStatus(lastRadarText + (n ? ` · ⚠ ${n} ${n === 1 ? 'Störung' : 'Störungen'}` : '') + (soon ? ` · 📅 ${soon} angekündigt` : '') + (shapesBuilding ? ' · Linienwege werden ergänzt…' : ''), false);
    }

    function zoomScale() {
        const z = map ? map.getZoom() : 13;
        return z >= 17 ? 2 : z >= 16 ? 1.6 : z >= 15 ? 1.3 : z >= 14 ? 1.0 : z >= 13 ? 0.8 : 0.6;
    }

    // ---------------------------------------------------------
    // Geometry
    // ---------------------------------------------------------
    function prepShape(pts) {
        const xy = pts.map(p => [p[1] * M_LON, p[0] * M_LAT]);
        const cum = [0];
        for (let i = 1; i < xy.length; i++) {
            cum.push(cum[i - 1] + Math.hypot(xy[i][0] - xy[i - 1][0], xy[i][1] - xy[i - 1][1]));
        }
        return { pts, xy, cum, total: cum[cum.length - 1] || 0 };
    }

    // nearest point on the shape within the index window [lo, hi]
    function project(sh, pos, lo, hi) {
        const n = sh.pts.length;
        if (n < 2) return null;
        lo = Math.max(0, lo || 0);
        hi = Math.min(n - 2, hi == null ? n - 2 : hi);
        const px = pos[1] * M_LON, py = pos[0] * M_LAT;
        let best = null;
        for (let i = lo; i <= hi; i++) {
            const a = sh.xy[i], b = sh.xy[i + 1];
            const dx = b[0] - a[0], dy = b[1] - a[1];
            const len2 = dx * dx + dy * dy;
            let f = len2 > 0 ? ((px - a[0]) * dx + (py - a[1]) * dy) / len2 : 0;
            f = Math.max(0, Math.min(1, f));
            const d = Math.hypot(a[0] + dx * f - px, a[1] + dy * f - py);
            if (!best || d < best.d - 0.5) best = { i, f, d };
        }
        if (!best) return null;
        const a = sh.pts[best.i], b = sh.pts[best.i + 1];
        best.pt = [a[0] + (b[0] - a[0]) * best.f, a[1] + (b[1] - a[1]) * best.f];
        best.along = sh.cum[best.i] + (sh.cum[best.i + 1] - sh.cum[best.i]) * best.f;
        return best;
    }

    function pointAtAlong(sh, s) {
        const { cum, pts } = sh;
        if (s <= 0) return { i: 0, pt: pts[0] };
        if (s >= sh.total) return { i: pts.length - 2, pt: pts[pts.length - 1] };
        let lo = 0, hi = cum.length - 1;
        while (hi - lo > 1) { const m = (lo + hi) >> 1; if (cum[m] <= s) lo = m; else hi = m; }
        const f = (s - cum[lo]) / Math.max(1e-6, cum[lo + 1] - cum[lo]);
        const a = pts[lo], b = pts[lo + 1];
        return { i: lo, pt: [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f] };
    }

    function ptsBetween(sh, s0, s1) {
        if (s1 <= s0) return [];
        const a = pointAtAlong(sh, s0), b = pointAtAlong(sh, s1);
        const out = [a.pt];
        for (let i = a.i + 1; i <= b.i; i++) out.push(sh.pts[i]);
        out.push(b.pt);
        return out;
    }

    // ---------------------------------------------------------
    // Map setup
    // ---------------------------------------------------------
    function createMap() {
        map = L.map('liveMap', {
            preferCanvas: lowQ,            // one canvas instead of hundreds of SVG paths
            zoomAnimation: !lowQ,
            fadeAnimation: !lowQ,
            markerZoomAnimation: !lowQ,
            center: CENTER,
            zoom: 13,
            minZoom: 11,
            maxZoom: 18,
            zoomControl: false,
            attributionControl: true,
        });
        map._zoomAnimAtInit = map._zoomAnimated;
        L.control.zoom({ position: 'bottomright' }).addTo(map);
        map.attributionControl.setPrefix(false);
        tileLayer = L.tileLayer(tileUrl('base'), {
            keepBuffer: lowQ ? 0 : 2,
            updateWhenZooming: !lowQ,
            updateWhenIdle: lowQ,
            maxZoom: 19,
            maxNativeZoom: 16,
            attribution: 'Karte © Esri, HERE, Garmin, © OpenStreetMap-Mitwirkende · Gleise © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> · Linienwege & Live-Daten: INSA/HAFAS',
        });
        if (!ultraQ) tileLayer.addTo(map);

        const pane = (name, z, pointer) => {
            map.createPane(name);
            map.getPane(name).style.zIndex = z;
            if (!pointer) map.getPane(name).style.pointerEvents = 'none';
        };
        pane('tracks', 404);
        pane('buslines', 408, true);
        pane('tramlines', 412, true);
        pane('focusLow', 414);
        pane('focusHigh', 416);
        pane('disruptions', 418, true);
        pane('stations', 420, true);
        pane('labels', 430);
        pane('focusMarks', 640, true);

        labelLayer = L.tileLayer(tileUrl('labels'), { maxZoom: 19, maxNativeZoom: 16, pane: 'labels', opacity: 0.85 }).addTo(map);
        updateLabelsFn = () => updateLabels();
        const updateLabels = () => {
            if (!labelLayer) return;
            const show = map.getZoom() <= 13 && !lowQ;     // Sparmodus: no extra label tiles
            if (show && !map.hasLayer(labelLayer)) labelLayer.addTo(map);
            if (!show && map.hasLayer(labelLayer)) map.removeLayer(labelLayer);
        };
        map.on('zoomend', () => {
            if (!lowQ) applyLineOffsets();
            applyAllStyles();
            updateStationVisibility();
            updateLabels();
        });
        map.on('click', () => { if (focus) clearFocus(); });
        document.querySelector('.map-shell')?.setAttribute('data-theme', theme);
        createFocusCard();
    }

    // ---------------------------------------------------------
    // Physical track network + stations (OpenStreetMap)
    // ---------------------------------------------------------
    async function loadNetwork() {
        if (networkLoaded) return;
        setStatus('Gleisnetz wird geladen…', true);
        try {
            const res = await fetch(`${opts.apiBase}/network`);
            const data = await res.json();
            if (!data.lines && !data.tracks) throw new Error(data.error || 'keine Daten');
            networkData = data;
            drawTracks(data);
            drawStations();
            networkLoaded = true;
        } catch (e) {
            console.warn('Netz konnte nicht geladen werden:', e);
            setStatus('Gleisnetz nicht verfügbar – Fahrzeuge werden trotzdem angezeigt', false);
        }
    }

    function drawTracks(data) {
        if (ultraQ) return;
        let segs = data.tracks || [];
        if (!segs.length) segs = (data.lines || []).flatMap(l => l.segs || []);
        if (!segs.length) return;
        ['rail'].forEach(role => {
            const layer = L.polyline(segs, { pane: 'tracks', interactive: false, lineCap: 'round', lineJoin: 'round',
                smoothFactor: lowQ ? 2.5 : 1.2, ...lineRenderer() });
            layer.addTo(map);
            trackLayers.push({ layer, role });
        });
        applyTrackStyles();
    }

    function applyTrackStyles() {
        if (!map) return;
        const z = map.getZoom();
        const s = zoomScale();
        const p = palette();
        const fade = focus ? 0.55 : 1;
        // plain dark-grey track network (incl. Wendeschleifen and depot tracks)
        trackLayers.forEach(({ layer }) => {
            layer.setStyle({ color: p.rail, weight: (z >= 15 ? 3.4 : 2.4) * s, opacity: 0.9 * fade });
        });
    }

    // ---------------------------------------------------------
    // Stops as real "Haltestellenschild": yellow circle with green H + the lines serving it
    // (lines per stop come from the live trips; OSM tram stops fill the gaps)
    // ---------------------------------------------------------
    let stationSig = '';
    const normStop = (n) => String(n || '').replace(/^Magdeburg,\s*/i, '').trim();

    function drawStations() {
        if (!map) return;
        const stops = new Map(); // name -> {name, lat, lon, n, lines:Set}
        const add = (name, lat, lon, key) => {
            const nm = normStop(name);
            if (!nm || lat == null) return;
            let st = stops.get(nm);
            if (!st) { st = { name: nm, lat, lon, n: 0, lines: new Set() }; stops.set(nm, st); }
            st.n++;
            st.lat += (lat - st.lat) / st.n;
            st.lon += (lon - st.lon) / st.n;
            if (key) st.lines.add(key);
        };
        lineShapes.forEach((e, key) => (e.meta.stops || []).forEach(([nm, lat, lon]) => add(nm, lat, lon, key)));
        // OSM tram stops: merge into a live stop with the same name or within ~80 m, otherwise add
        const near = (lat, lon) => {
            let best = null, bd = 80;
            stops.forEach(st => {
                const d = Math.hypot((st.lat - lat) * M_LAT, (st.lon - lon) * M_LON);
                if (d < bd) { bd = d; best = st; }
            });
            return best;
        };
        ((networkData && networkData.stations) || []).forEach(st => {
            const nm = normStop(st.name);
            let target = stops.get(nm) || near(st.lat, st.lon);
            if (!target) {
                add(st.name, st.lat, st.lon, null);
                target = stops.get(nm);
            }
            if (target) (st.lines || []).forEach(r => target.lines.add(`tram:${r}`));
        });
        const sig = [...stops.values()].map(st => st.name + ':' + [...st.lines].sort().join(',')).sort().join('|');
        if (sig === stationSig && stationLayer) return;
        stationSig = sig;
        const wasOn = stationLayer && map.hasLayer(stationLayer);
        if (stationLayer) map.removeLayer(stationLayer);
        stationLayer = L.layerGroup();
        const sortKeys = (a, b) => (a.startsWith('tram:') ? 0 : 1) - (b.startsWith('tram:') ? 0 : 1) || keyNum(a) - keyNum(b) || a.localeCompare(b);
        stops.forEach(st => {
            const keys = [...st.lines].sort(sortKeys);
            const badges = keys.map(k => {
                const c = colorForKey(k);
                return `<span class="hst-l${k.startsWith('bus:') ? ' bus' : ''}${darkText(c)}" style="--lc:${c}">${escapeHtml(keyShort(k))}</span>`;
            }).join('');
            const icon = L.divIcon({
                className: 'hst-icon',
                iconSize: [0, 0],
                html: `<div class="hst"><div class="hst-pole"></div><div class="hst-h">H</div></div>`,
            });
            const m = L.marker([st.lat, st.lon], { icon, pane: 'stations', keyboard: false, bubblingMouseEvents: false });
            // on tap: the lines serving the stop and its next departures (live)
            m.bindPopup(() => `<div class="hst-pop">
                    <div class="hst-pop-head"><span class="hst-pop-h">H</span><strong>${escapeHtml(st.name)}</strong></div>
                    ${badges ? `<div class="hst-pop-lines">${badges}</div>` : ''}
                    <div class="hst-deps" aria-live="polite"><div class="hst-dep-wait">Abfahrten werden geladen …</div></div>
                    <button type="button" class="hst-all" hidden>Alle Abfahrten</button>
                </div>`, { className: 'mv-popup hst-popup', closeButton: true, offset: [0, -34], maxWidth: 340, minWidth: 290, maxHeight: Math.max(260, Math.min(520, window.innerHeight - 300)), autoPanPaddingTopLeft: [16, 120], autoPanPaddingBottomRight: [16, 90] });
            m.on('popupopen', e => { e.popup._panned = false; openStopBoard(e.popup, st); });
            m.on('popupclose', () => closeStopBoard());
            m.addTo(stationLayer);
        });
        if (wasOn) stationLayer.addTo(map);
        updateStationVisibility();
    }

    // ------------------------------------------------------------------
    // Departures at a stop sign (popup), refreshed every 30 s while open
    // ------------------------------------------------------------------
    const stopIds = new Map();          // "name|lat|lon" -> {id, name}
    let boardTimer = null;

    function depEpoch(d) {
        const m = /^(\d{1,2}):(\d{2})/.exec(d.time || '');
        if (!m) return null;
        const t = new Date();
        t.setDate(t.getDate() + (d.day_offset || 0));
        t.setHours(+m[1], +m[2], 0, 0);
        return t.getTime() + (d.delay || 0) * 60000;
    }

    async function stopIdFor(st) {
        const k = `${st.name}|${st.lat.toFixed(4)}|${st.lon.toFixed(4)}`;
        if (stopIds.has(k)) return stopIds.get(k);
        const res = await fetch(`${opts.apiBase}/stop-id?name=${encodeURIComponent(st.name)}&lat=${st.lat}&lon=${st.lon}`);
        if (!res.ok) throw new Error('Haltestelle nicht gefunden');
        const data = await res.json();
        stopIds.set(k, data);
        return data;
    }

    function renderStopBoard(box, deps, st, nextAt) {
        // the stop's LED board(s) – like the DFI at the platform
        if (window.MVBDfi) {
            const list = (Array.isArray(deps) ? deps : []).filter(d => { const t = depEpoch(d); return t != null && t > Date.now() - 60000; });
            window.MVBDfi.render(box, list, { station: { name: (st && st.name) || '' }, nowMode: true, nextAt });
            return;
        }
        const now = Date.now();
        const list = (Array.isArray(deps) ? deps : [])
            .map(d => ({ d, t: depEpoch(d) }))
            .filter(x => x.t != null && x.t > now - 60000)
            .sort((a, b) => a.t - b.t)
            .slice(0, 6);
        if (!list.length) { box.innerHTML = '<div class="hst-dep-wait">Gerade keine Abfahrten.</div>'; return; }
        box.innerHTML = list.map(({ d, t }) => {
            const mins = Math.round((t - now) / 60000);
            const when = d.cancelled ? 'fällt aus' : (mins <= 0 ? 'jetzt' : (mins < 60 ? `${mins} Min` : new Date(t).toTimeString().slice(0, 5)));
            const c = /^#[0-9a-f]{6}$/i.test(d.lineColor || '') ? d.lineColor : '#64748b';
            const short = String(d.line || '').replace(/^(Str|Bus|Tram)\s*/i, '');
            const delay = d.cancelled ? '' : (d.delay > 0 ? `<em class="late">+${d.delay}</em>` : (d.delay < 0 ? `<em class="early">${d.delay}</em>` : ''));
            return `<div class="hst-dep${d.cancelled ? ' cnl' : ''}"><span class="hst-dep-l${darkText(c)}" style="--lc:${c}">${escapeHtml(short)}</span>`
                + `<span class="hst-dep-dir">${escapeHtml(d.direction || '')}</span>`
                + `<span class="hst-dep-t">${escapeHtml(when)}${delay}</span></div>`;
        }).join('');
    }

    // next departure further ahead (up to 8 h) – asked at most every 5 min per stop
    const nextServiceCache = new Map();
    async function nextServiceAt(station) {
        const hit = nextServiceCache.get(station.id);
        if (hit && Date.now() - hit.at < 5 * 60000) return hit.next;
        let next = null;
        try {
            const res = await fetch(`${opts.apiBase}/departures?station_id=${encodeURIComponent(station.id)}&duration=480`);
            const data = await res.json();
            if (res.ok) next = window.MVBDfi.nextDeparture(Array.isArray(data) ? data : (data.departures || []));
        } catch (e) { /* unknown – the board then just says good night */ }
        nextServiceCache.set(station.id, { at: Date.now(), next });
        return next;
    }

    function openStopBoard(popup, st) {
        closeStopBoard();
        // always look the nodes up again: never call popup.update() here – Leaflet would rebuild the
        // content from the template and throw the loaded departures away
        const part = (sel) => { const r = popup.getElement && popup.getElement(); return r && r.querySelector(sel); };
        if (!part('.hst-deps')) return;
        let station = null;
        const load = async () => {
            try {
                station = station || await stopIdFor(st);
                const res = await fetch(`${opts.apiBase}/departures?station_id=${encodeURIComponent(station.id)}&duration=60`);
                const data = await res.json();
                if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
                const box = part('.hst-deps');
                if (!box || !popup.isOpen()) return;
                const deps = Array.isArray(data) ? data : (data.departures || []);
                // nothing in the next hour (night / service break): look further ahead for "wieder da ab ca. …"
                let nextAt = null;
                if (window.MVBDfi && window.MVBDfi.isNight(new Date()) && !window.MVBDfi.nextDeparture(deps)) nextAt = await nextServiceAt(station);
                if (!popup.isOpen()) return;
                renderStopBoard(box, deps, station || st, nextAt);
                const all = part('.hst-all');
                if (all) all.hidden = false;
                if (popup._updateLayout) { popup._updateLayout(); popup._updatePosition(); if (!popup._panned && popup._adjustPan) { popup._panned = true; popup._adjustPan(); } }
            } catch (e) {
                console.warn('Haltestellen-Abfahrten:', e);
                const box = part('.hst-deps');
                if (box && popup.isOpen()) box.innerHTML = '<div class="hst-dep-wait">Abfahrten gerade nicht verfügbar.</div>';
            }
        };
        const all = part('.hst-all');
        if (all) all.onclick = () => {
            if (!station || !window.MVBApp) return;
            window.MVBApp.setCurrentStation({ id: station.id, name: station.name });
            window.MVBApp.switchTab('departures');
            if (window.MVBApp.setPlanView) window.MVBApp.setPlanView('board');
            if (window.MVBApp.fetchDepartures) window.MVBApp.fetchDepartures();
        };
        load();
        boardTimer = setInterval(load, 30000);
    }

    function closeStopBoard() {
        clearInterval(boardTimer);
        boardTimer = null;
    }

    function updateStationVisibility() {
        if (!map || !stationLayer) return;
        const z = map.getZoom();
        const el = map.getContainer();
        // stop signs only when zoomed in really close
        el.classList.toggle('hst-full', z >= 16);
        const show = z >= (lowQ ? 17 : 16);
        if (show && !map.hasLayer(stationLayer)) stationLayer.addTo(map);
        if (!show && map.hasLayer(stationLayer)) map.removeLayer(stationLayer);
    }

    // ---------------------------------------------------------
    // Störungen (Verkehrsmelder): Umleitung, gesperrter Abschnitt, betroffene Halte.
    // "erledigt" → the server leaves it out and the line is drawn normally again.
    // ---------------------------------------------------------
    const disr = { items: [], layer: null, timer: null, sig: '' };
    // Fahrtenschreiber: Wagennummer / Kurs der Fahrzeuge, soweit heute jemand sie gemeldet hat
    const fts = { data: {}, sig: '' };
    async function loadFts() {
        try {
            const d = await fetch(`${opts.apiBase}/fts/live`).then(r => r.json());
            fts.data = d.vehicles || {};
            const sig = JSON.stringify(fts.data);
            if (sig !== fts.sig) {
                fts.sig = sig;
                if (focus && focus.kind === 'trip' && fts.data[focus.id]) renderFocusCard();
            }
        } catch (e) { /* optional */ }
    }
    function ftsLine(id) {
        const f = fts.data[id];
        if (!f) return '';
        const w = (f.vehicles || []).join(' + ');
        const parts = [];
        if (w) parts.push(`<b>Wagen ${escapeHtml(w)}</b>${f.type && f.type !== 'andere' ? ` (${escapeHtml(f.type)})` : ''}`);
        if (f.kurs) parts.push(`Kurs ${escapeHtml(f.kurs)}`);
        const src = f.sure ? `gemeldet ${escapeHtml(f.seen)}${f.stop ? ' · ' + escapeHtml(f.stop) : ''}`
            : (w ? `vermutlich – Kurs heute ${escapeHtml(f.seen)} gemeldet` : 'aus früheren Meldungen');
        return `<div class="mf-fts"><span aria-hidden="true">🚋</span><span>${parts.join(' · ')}<small>${src}</small></span></div>`;
    }

    async function loadDisruptions() {
        if (disr.timer) clearTimeout(disr.timer);
        try {
            const res = await fetch(`${opts.apiBase}/disruptions/map`);
            const data = await res.json();
            if (Array.isArray(data.items)) drawDisruptions(data.items.filter(it => !it.done));
        } catch (e) {
            console.warn('Störungen nicht verfügbar:', e);
        }
        loadFts();
        refreshStatus();
        if (visible) disr.timer = setTimeout(loadDisruptions, 60000);
    }

    // a picture for what happened (shown until the message says "erledigt")
    const DZ_ICONS = {
        parked: { label: 'Falschparker', svg: '<path d="M4.5 16l1.7-5A2.2 2.2 0 0 1 8.3 9.5h7.4a2.2 2.2 0 0 1 2.1 1.5l1.7 5v4a.6.6 0 0 1-.6.6h-1.600a.6.6 0 0 1-.6-.6v-1.500H7.300v1.500a.6.6 0 0 1-.6.6H5.100a.6.6 0 0 1-.6-.6z" fill="currentColor"/><text x="12" y="7.500" text-anchor="middle" font-size="8" font-weight="900" fill="currentColor">P</text>' },
        accident: { label: 'Unfall', svg: '<path d="M5 15l1.6-4.6A2 2 0 0 1 8.5 9h7a2 2 0 0 1 1.9 1.4L19 15v3.5a.5.5 0 0 1-.5.5H17a.5.5 0 0 1-.5-.5V17h-9v1.5a.5.5 0 0 1-.5.5H5.5a.5.5 0 0 1-.5-.5z" fill="currentColor"/><circle cx="8" cy="14.2" r="1.1" fill="#dc2626"/><circle cx="16" cy="14.2" r="1.1" fill="#dc2626"/><path d="M12 1.5l1 2.6 2.4-1.2-.9 2.6 2.7.3-2.2 1.6" stroke="currentColor" stroke-width="1.4" fill="none" stroke-linejoin="round"/><path d="M12 1.5l-1 2.6-2.4-1.2.9 2.6-2.7.3 2.2 1.6" stroke="currentColor" stroke-width="1.4" fill="none" stroke-linejoin="round"/>' },
        construction: { label: 'Baustelle', svg: '<path d="M10.2 3h3.6l4.4 14H5.8z" fill="currentColor"/><path d="M8.6 9h6.8M7.4 13h9.2" stroke="#f59e0b" stroke-width="2"/><rect x="3.5" y="17" width="17" height="3" rx="1" fill="currentColor"/>' },
        police: { label: 'Einsatz', svg: '<path d="M7 17v-5a5 5 0 0 1 10 0v5z" fill="currentColor"/><rect x="5" y="17" width="14" height="3" rx="1" fill="currentColor"/><path d="M12 2v2.5M4.2 5.2l1.8 1.8M19.8 5.2L18 7M2 11h2.5M19.5 11H22" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>' },
        event: { label: 'Veranstaltung', svg: '<path d="M5 21V3" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M6 4h12l-3 4 3 4H6z" fill="currentColor"/>' },
        defect: { label: 'Technische Störung', svg: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.2L3.5 17.3a1.8 1.8 0 0 0 2.5 2.5l5.8-5.8a4 4 0 0 0 5.2-5.4l-2.4 2.4-2.1-.4-.4-2.1z" fill="currentColor"/>' },
        weather: { label: 'Unwetter', svg: '<path d="M7 15a4 4 0 0 1-.4-8 5.5 5.5 0 0 1 10.6 1.6A3.3 3.3 0 0 1 17 15z" fill="currentColor"/><path d="M11.5 13l-2 4h3l-2 4" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linejoin="round"/>' },
        other: { label: 'Störung', svg: '<path d="M12 3L2.5 20h19z" fill="currentColor"/><path d="M12 9.5v5" stroke="#f59e0b" stroke-width="2.2" stroke-linecap="round"/><circle cx="12" cy="17.2" r="1.3" fill="#f59e0b"/>' },
    };
    const dzIcon = (kind) => DZ_ICONS[kind] || DZ_ICONS.other;
    const dzSvg = (kind, size) => `<svg viewBox="0 0 24 24" width="${size}" height="${size}" aria-hidden="true">${dzIcon(kind).svg}</svg>`;

    // announced only (starts in the future): shown as a note, clearly different from a real closure
    const deDate = (iso, year) => { const [y, m, d] = String(iso || '').split('-'); return d ? `${d}.${m}.${year ? y : ''}` : ''; };
    const CAL_SVG = (size) => `<svg viewBox="0 0 24 24" width="${size}" height="${size}" aria-hidden="true"><rect x="3.5" y="5" width="17" height="15.5" rx="2.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="M3.5 10h17M8 2.8v4M16 2.8v4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`;
    function disrSpan(it) {
        if (it.from && it.until) return `${deDate(it.from, true)} bis ${deDate(it.until, true)}`;
        return it.from ? `ab ${deDate(it.from, true)}` : it.until ? `bis ${deDate(it.until, true)}` : '';
    }

    function disrPopup(it, lineKeys) {
        const badges = lineKeys.map(k => {
            const m = lineShapes.get(k)?.meta;
            const short = m ? m.short : k.split(':').slice(1).join(':');
            const col = m ? m.color : '#64748b';
            return `<span class="dz-badge" style="--lc:${escapeHtml(col)}">${escapeHtml(short)}</span>`;
        }).join('');
        const text = (it.desc || '').trim();
        const span = disrSpan(it);
        const note = it.starts ? `<div class="dz-soon-note">${CAL_SVG(16)}<span><b>Angekündigt – gilt noch nicht</b>${escapeHtml(span)}</span></div>`
            : span ? `<small class="dz-span">Zeitraum: ${escapeHtml(span)}</small>` : '';
        return `<div class="dz-pop dz-${escapeHtml(it.kind || 'other')}${it.critical ? ' crit' : ''}">${note}<div class="dz-head"><span class="dz-kind">${dzSvg(it.kind, 16)}${escapeHtml(dzIcon(it.kind).label)}</span>${badges}</div>`
            + `<strong>${escapeHtml(it.title || 'Störung')}</strong>${it.time ? `<small>${escapeHtml(it.time)}</small>` : ''}`
            + (text ? `<p class="dz-text">${escapeHtml(text)}</p>` : '') + '</div>';
    }

    // a jagged line along the street: small sideways kinks every ~18 m (always the same for the same street)
    function crackPath(run) {
        const out = [run[0]];
        let seed = 17;
        const rnd = () => { seed = (seed * 9301 + 49297) % 233280; return seed / 233280; };
        for (let i = 1; i < run.length; i++) {
            const [a0, o0] = run[i - 1], [a1, o1] = run[i];
            const dy = (a1 - a0) * M_LAT, dx = (o1 - o0) * M_LON, len = Math.hypot(dx, dy);
            const n = Math.max(1, Math.round(len / 18));
            for (let k = 1; k <= n; k++) {
                const t = k / n;
                let la = a0 + (a1 - a0) * t, lo = o0 + (o1 - o0) * t;
                if (k < n && len > 0) {
                    const off = (rnd() - 0.5) * 9;            // metres to the side
                    la += (dx / len) * off / M_LAT;
                    lo += (-dy / len) * off / M_LON;
                }
                out.push([la, lo]);
            }
        }
        return out;
    }

    function drawDisruptions(items) {
        const crack = theme === 'wings' && !lowQ;          // Nacht-Design: a closed street is a violet crack
        const sig = JSON.stringify(items.map(it => [it.id, it.lines, it.detour, it.closed, it.pins, it.starts, it.from, it.until, it.desc])) + (lowQ ? 'L' : 'H') + (crack ? 'W' : '');
        disr.items = items;
        if (sig === disr.sig && disr.layer) return;
        disr.sig = sig;
        if (disr.layer) map.removeLayer(disr.layer);
        const g = L.layerGroup();
        const rend = lineRenderer();
        items.forEach(it => {
            const popup = () => disrPopup(it, it.lines || []);
            // the closed street (from the message, looked up in OpenStreetMap)
            Object.entries(it.closed || {}).forEach(([street, runs]) => runs.forEach(run => {
                if (run.length < 2) return;
                if (it.starts) {
                    L.polyline(run, { pane: 'disruptions', color: '#fff', weight: 9, opacity: 0.75, lineCap: 'round', interactive: false, ...rend }).addTo(g);
                    L.polyline(run, { pane: 'disruptions', color: '#2563eb', weight: 5, opacity: 0.95, dashArray: '9 9', lineCap: 'round', interactive: true, ...rend })
                        .bindTooltip(`${escapeHtml(street)}: ab ${deDate(it.starts)} gesperrt`, { sticky: true, className: 'map-tooltip' })
                        .bindPopup(popup, { maxWidth: 300, className: 'dz-popup' }).addTo(g);
                    return;
                }
                if (crack) {
                    const jag = crackPath(run);
                    L.polyline(jag, { pane: 'disruptions', color: '#d946ef', weight: 12, opacity: 0.45, lineCap: 'round', lineJoin: 'miter', interactive: false, className: 'dz-crack-glow', ...rend }).addTo(g);
                    L.polyline(jag, { pane: 'disruptions', color: '#0b0510', weight: 5.5, opacity: 0.95, lineCap: 'round', lineJoin: 'miter', interactive: false, ...rend }).addTo(g);
                    L.polyline(jag, { pane: 'disruptions', color: '#f5d0fe', weight: 2, opacity: 0.95, lineCap: 'round', lineJoin: 'miter', interactive: false, className: 'dz-crack', ...rend }).addTo(g);
                    L.polyline(run, { pane: 'disruptions', color: '#000', weight: 16, opacity: 0, interactive: true, ...rend })
                        .bindTooltip(`${escapeHtml(street)} gesperrt`, { sticky: true, className: 'map-tooltip' })
                        .bindPopup(popup, { maxWidth: 300, className: 'dz-popup' }).addTo(g);
                    return;
                }
                if (!lowQ) L.polyline(run, { pane: 'disruptions', color: '#fff', weight: 9, opacity: 0.7, lineCap: 'round', interactive: false, ...rend }).addTo(g);
                L.polyline(run, { pane: 'disruptions', color: '#dc2626', weight: 6, opacity: 0.95, dashArray: '1 10', lineCap: 'round', interactive: true, ...rend })
                    .bindTooltip(`${escapeHtml(street)} gesperrt`, { sticky: true, className: 'map-tooltip' })
                    .bindPopup(popup, { maxWidth: 300, className: 'dz-popup' }).addTo(g);
            }));
            Object.entries(it.detour || {}).forEach(([key, runs]) => runs.forEach(run => {
                const col = lineShapes.get(key)?.meta?.color || '#f59e0b';
                if (!lowQ) L.polyline(run, { pane: 'disruptions', color: '#f59e0b', weight: 11, opacity: 0.35, lineCap: 'round', interactive: false, ...rend }).addTo(g);
                L.polyline(run, { pane: 'disruptions', color: col, weight: 4, opacity: 1, dashArray: '10 7', lineCap: 'round', interactive: true, ...rend })
                    .bindTooltip(`Umleitung Linie ${escapeHtml(key.split(':')[1])}`, { sticky: true, className: 'map-tooltip' })
                    .bindPopup(popup, { maxWidth: 300, className: 'dz-popup' }).addTo(g);
                const mid = run[Math.floor(run.length / 2)];
                if (!lowQ) L.marker(mid, { pane: 'disruptions', interactive: false, icon: L.divIcon({ className: 'dz-label', html: '<span>Umleitung</span>', iconSize: null }) }).addTo(g);
            }));
            const stopNames = new Set((it.stops || []).map(s => s.name));
            (it.pins || []).forEach(p => {
                const atStop = stopNames.has(p.label);
                if (it.starts) {
                    L.marker([p.lat, p.lon], { pane: 'disruptions', keyboard: true, title: `Angekündigt ab ${deDate(it.starts)}: ${it.title || 'Störung'}`,
                        icon: L.divIcon({ className: 'dz-soon', html: `<span>${CAL_SVG(15)}ab ${deDate(it.starts)}</span>`, iconSize: [96, 28], iconAnchor: atStop ? [-8, 26] : [48, 14] }) })
                        .bindPopup(popup, { maxWidth: 300, className: 'dz-popup' }).addTo(g);
                    return;
                }
                L.marker([p.lat, p.lon], { pane: 'disruptions', keyboard: true, title: `${it.title || 'Störung'}${p.label ? ' – ' + p.label : ''}`,
                    icon: L.divIcon({ className: `dz-pin dz-${it.kind || 'other'}${it.critical ? ' crit' : ''}`, html: `<span>${dzSvg(it.kind, lowQ ? 18 : 22)}</span>`,
                        iconSize: [34, 34], iconAnchor: atStop ? [-8, 30] : [17, 17] }) })
                    .bindPopup(popup, { maxWidth: 300, className: 'dz-popup' }).addTo(g);
            });
        });
        disr.layer = g.addTo(map);
    }

    // ---------------------------------------------------------
    // Current line routes (live timetable polylines)
    // ---------------------------------------------------------
    async function loadLineShapes() {
        if (shapesTimer) clearTimeout(shapesTimer);
        let next = SHAPES_SLOW_MS;
        try {
            const res = await fetch(`${opts.apiBase}/line-shapes`);
            const data = await res.json();
            if (Array.isArray(data.lines)) { lastLines = data.lines; drawLineShapes(data.lines); }
            shapesBuilding = !!(data.building || data.pending);
            if (shapesBuilding) next = SHAPES_FAST_MS;
        } catch (e) {
            console.warn('Linienwege nicht verfügbar:', e);
            next = SHAPES_FAST_MS * 2;
        }
        refreshStatus();
        if (visible) shapesTimer = setTimeout(loadLineShapes, next);
    }

    function drawLineShapes(lines) {
        const seen = new Set();
        lines.forEach(line => {
            if (!line.key || !line.shapes || !line.shapes.length) return;
            seen.add(line.key);
            const sig = (lowQ ? 'L' : 'H') + line.color + '|' + line.shapes.map(s => s.length + ':' + (s[0] || []).join(',')).join(';');
            const existing = lineShapes.get(line.key);
            if (existing && existing.sig === sig) { existing.meta = line; return; }
            if (existing) existing.layers.forEach(({ layer }) => map.removeLayer(layer));
            const isBus = line.type === 'bus';
            // trams are drawn as a track (sleepers + two rails), buses as a road (kerbs, asphalt, centre line)
            // Sparmodus: one plain line per route on a shared canvas – no rails, no road markings, no tooltips
            const roles = lowQ ? ['plain'] : (isBus ? ['edge', 'asphalt', 'center'] : ['casing', 'sleepers', 'rails', 'gap']);
            const layers = roles.map(role => {
                const layer = L.polyline(line.shapes, {
                    pane: isBus ? 'buslines' : 'tramlines',
                    interactive: role === 'casing' || role === 'rails' || role === 'edge' || role === 'plain',
                    bubblingMouseEvents: false,
                    lineCap: role === 'sleepers' || role === 'center' ? 'butt' : 'round',
                    lineJoin: 'round',
                    smoothFactor: lowQ ? 2.5 : 1,
                    ...lineRenderer(),
                });
                layer.on('click', () => setLineFocus(line.key));
                if (!lowQ) {
                    layer.on('mouseover', () => { if (!focus) layer.getElement()?.classList.add('ml-hover'); });
                    layer.on('mouseout', () => layer.getElement()?.classList.remove('ml-hover'));
                    layer.bindTooltip(`Linie ${escapeHtml(line.short)}`, { sticky: true, className: 'map-tooltip ml-tip', direction: 'top', offset: [0, -8] });
                }
                layer.addTo(map);
                return { layer, role };
            });
            lineShapes.set(line.key, { meta: line, layers, sig, isBus });
        });
        if (!lowQ) {                       // side-by-side corridors cost a lot of CPU: not in the Sparmodus
            computeBundles();
            applyLineOffsets();
        }
        restackLines();
        applyLineStyles();
        drawStations();
        rebuildLegend();
        if (focus && focus.kind === 'line') renderFocusCard();
    }

    // ---------------------------------------------------------
    // Shared corridors: lines that use the same street / track are drawn
    // side by side (like on a transit map) instead of on top of each other.
    // ---------------------------------------------------------
    const BUNDLE_STEP_M = 14;    // resampling distance
    const BUNDLE_CELL_M = 22;    // grid cell for "same corridor"
    const BUNDLE_MAX_ANGLE = 32; // degrees – crossings are not corridors

    function resampleShape(pts) {
        if (pts.length < 2) return pts.slice();
        const out = [pts[0]];
        let carry = 0;
        for (let i = 1; i < pts.length; i++) {
            const a = pts[i - 1], b = pts[i];
            const dx = (b[1] - a[1]) * M_LON, dy = (b[0] - a[0]) * M_LAT;
            const len = Math.hypot(dx, dy);
            if (len < 0.01) continue;
            let t = BUNDLE_STEP_M - carry;
            while (t <= len) {
                out.push([a[0] + (b[0] - a[0]) * t / len, a[1] + (b[1] - a[1]) * t / len]);
                t += BUNDLE_STEP_M;
            }
            carry = len - (t - BUNDLE_STEP_M);
        }
        const last = pts[pts.length - 1];
        const prev = out[out.length - 1];
        if (prev[0] !== last[0] || prev[1] !== last[1]) out.push(last);
        return out;
    }

    function computeBundles() {
        ['tram', 'bus'].forEach(mode => {
            const entries = [...lineShapes.entries()].filter(([, e]) => (mode === 'bus') === !!e.isBus);
            const cells = new Map(); // cell -> Map(lineKey -> [angles])
            const prepared = entries.map(([key, e]) => {
                const shapes = (e.meta.shapes || []).map(sh => {
                    const pts = resampleShape(sh);
                    const n = pts.length;
                    const dir = new Array(n);
                    for (let i = 0; i < n; i++) {
                        const a = pts[Math.max(0, i - 2)], b = pts[Math.min(n - 1, i + 2)];
                        let ue = (b[1] - a[1]) * M_LON, un = (b[0] - a[0]) * M_LAT;
                        const l = Math.hypot(ue, un) || 1;
                        dir[i] = [ue / l, un / l];
                    }
                    return { pts, dir };
                });
                shapes.forEach(sh => sh.pts.forEach((p, i) => {
                    const cx = Math.round(p[1] * M_LON / BUNDLE_CELL_M), cy = Math.round(p[0] * M_LAT / BUNDLE_CELL_M);
                    const ck = cx + '|' + cy;
                    let m = cells.get(ck);
                    if (!m) { m = new Map(); cells.set(ck, m); }
                    const ang = (Math.atan2(sh.dir[i][1], sh.dir[i][0]) * 180 / Math.PI + 360) % 180;
                    if (!m.has(key)) m.set(key, []);
                    const arr = m.get(key);
                    if (arr.length < 4) arr.push(ang);
                }));
                return { key, e, shapes };
            });
            const order = (a, b) => keyNum(a) - keyNum(b) || String(a).localeCompare(String(b));
            const angDiff = (a, b) => { const d = Math.abs(a - b) % 180; return Math.min(d, 180 - d); };
            prepared.forEach(({ key, e, shapes }) => {
                e.bundled = shapes.map(sh => {
                    const n = sh.pts.length;
                    const raw = new Array(n);
                    for (let i = 0; i < n; i++) {
                        const p = sh.pts[i];
                        const ang = (Math.atan2(sh.dir[i][1], sh.dir[i][0]) * 180 / Math.PI + 360) % 180;
                        const cx = Math.round(p[1] * M_LON / BUNDLE_CELL_M), cy = Math.round(p[0] * M_LAT / BUNDLE_CELL_M);
                        const members = new Set([key]);
                        for (let ox = -1; ox <= 1; ox++) for (let oy = -1; oy <= 1; oy++) {
                            const m = cells.get((cx + ox) + '|' + (cy + oy));
                            if (!m) continue;
                            m.forEach((angs, k) => {
                                if (k !== key && angs.some(a => angDiff(a, ang) < BUNDLE_MAX_ANGLE)) members.add(k);
                            });
                        }
                        const list = [...members].sort(order);
                        raw[i] = list.indexOf(key) - (list.length - 1) / 2;
                    }
                    // smooth the slot changes so lines merge/split with a soft curve instead of a jump
                    const off = new Array(n);
                    const W = 4;
                    for (let i = 0; i < n; i++) {
                        let sum = 0, cnt = 0;
                        for (let j = Math.max(0, i - W); j <= Math.min(n - 1, i + W); j++) { sum += raw[j]; cnt++; }
                        off[i] = sum / cnt;
                    }
                    // stable side: the same corridor gets the same order in both travel directions
                    const sign = new Array(n);
                    const ref = [Math.cos(Math.PI / 3), Math.sin(Math.PI / 3)];
                    let state = (sh.dir[0][0] * ref[0] + sh.dir[0][1] * ref[1]) >= 0 ? 1 : -1;
                    for (let i = 0; i < n; i++) {
                        const dot = sh.dir[i][0] * ref[0] + sh.dir[i][1] * ref[1];
                        if (state > 0 && dot < -0.34) state = -1;
                        else if (state < 0 && dot > 0.34) state = 1;
                        sign[i] = state;
                    }
                    return { pts: sh.pts, dir: sh.dir, off, sign };
                });
            });
        });
    }

    function lineSpacingPx(isBus) {
        const z = map.getZoom();
        const s = zoomScale();
        const detail = z >= 14;
        return isBus ? (detail ? 8 : 2.8) * s : (detail ? 5.4 : 3.9) * s;
    }

    function applyLineOffsets() {
        if (!map) return;
        const z = map.getZoom();
        lineShapes.forEach(e => {
            if (!e.bundled) return;
            const spacing = lineSpacingPx(e.isBus);
            const shapes = e.bundled.map(sh => sh.pts.map((p, i) => {
                const o = sh.off[i];
                if (!o) return p;
                const pp = map.project(p, z);
                const d = sh.dir[i];
                // screen direction = (east, -north); its normal = (north, east)
                const nx = d[1] * sh.sign[i], ny = d[0] * sh.sign[i];
                const ll = map.unproject([pp.x + nx * o * spacing, pp.y + ny * o * spacing], z);
                return [ll.lat, ll.lng];
            }));
            e.layers.forEach(({ layer }) => layer.setLatLngs(shapes));
        });
    }

    // all casings below all rails, so neighbouring lines in a bundle don't hide each other
    function restackLines() {
        const groups = [
            { bus: false, roles: ['casing', 'sleepers', 'rails', 'gap'] },
            { bus: true, roles: ['edge', 'asphalt', 'center'] },
        ];
        const sorted = [...lineShapes.entries()].sort((a, b) => keyNum(b[0]) - keyNum(a[0]));
        groups.forEach(g => g.roles.forEach(role => sorted.forEach(([, e]) => {
            if (!!e.isBus !== g.bus) return;
            e.layers.forEach(l => { if (l.role === role) l.layer.bringToFront(); });
        })));
    }

    function lineVisible(entry) {
        return entry.isBus ? filters.bus : filters.tram;
    }

    function applyLineStyles() {
        if (!map) return;
        const z = map.getZoom();
        const s = zoomScale();
        const p = palette();
        lineShapes.forEach((e, key) => {
            const c = e.meta.color || '#888';
            const show = lineVisible(e);
            let k = 1;
            if (focus && focus.kind === 'line') k = focus.key === key ? 1 : 0.1;
            if (focus && focus.kind === 'trip') k = 0.12;
            if (!show) k = 0;
            const strong = focus && focus.kind === 'line' && focus.key === key;
            const detail = z >= 14;          // close enough to see rails / road markings
            const f = strong ? 1.35 : 1;
            e.layers.forEach(({ layer, role }) => {
                if (role === 'plain') {
                    layer.setStyle({ color: c, weight: (e.isBus ? (detail ? 3.2 : 1.8) : (detail ? 4.2 : 2.8)) * s * f,
                        opacity: (e.isBus ? 0.7 : 0.85) * k });
                    return;
                }
                if (e.isBus) {
                    // road: coloured kerbs, grey asphalt, dashed white centre line
                    const busOp = z <= 12 ? 0.45 : 0.8;
                    if (role === 'edge') layer.setStyle({ color: c, weight: (detail ? 7 : 2.2) * s * f, opacity: (strong ? 1 : busOp) * k });
                    else if (role === 'asphalt') layer.setStyle({ color: p.asphalt, weight: detail ? 4.6 * s * f : 0, opacity: detail ? 0.95 * k : 0 });
                    else if (role === 'center') layer.setStyle({ color: p.mark, weight: detail ? 0.9 * s * f : 0, opacity: detail ? 0.9 * k : 0, dashArray: `${3.5 * s} ${4 * s}` });
                } else {
                    // track: sleepers across, two rails in the line colour
                    if (role === 'casing') layer.setStyle({ color: p.casing, weight: (detail ? 8.5 : 5.6) * s * f, opacity: (focus ? (strong ? 0.9 : 0) : 0.75) * k });
                    else if (role === 'sleepers') layer.setStyle({ color: c, weight: detail ? 7.6 * s * f : 0, opacity: detail ? 0.28 * k : 0, dashArray: `${1.3 * s} ${4 * s}` });
                    else if (role === 'rails') layer.setStyle({ color: c, weight: (detail ? 4.4 : 3.4) * s * f, opacity: 0.82 * k });
                    else if (role === 'gap') layer.setStyle({ color: p.casing, weight: detail ? 2.2 * s * f : 0, opacity: detail ? 0.9 * k : 0 });
                }
            });
            if (strong) e.layers.forEach(({ layer }) => layer.bringToFront());
        });
        if (!focus || focus.kind !== 'line') restackLines();
    }

    function applyAllStyles() {
        applyTrackStyles();
        applyLineStyles();
        if (focus) updateFocusGeometry(true);
    }

    // ---------------------------------------------------------
    // Legend (line chips: trams, then buses)
    // ---------------------------------------------------------
    function rebuildLegend() {
        const legend = $('mapLegend');
        if (!legend) return;
        const keys = new Set(lineShapes.keys());
        vehicles.forEach(st => { if (st.key) keys.add(st.key); });
        const list = [...keys].filter(k => (k.startsWith('tram:') && filters.tram) || (k.startsWith('bus:') && filters.bus));
        list.sort((a, b) => (a.startsWith('tram:') ? 0 : 1) - (b.startsWith('tram:') ? 0 : 1) || keyNum(a) - keyNum(b) || a.localeCompare(b));
        // worst punctuality per line (late wins over early)
        const worst = new Map();
        vehicles.forEach(st => {
            const d = st.data.delay;
            if (!st.key || d == null) return;
            const w = worst.get(st.key) || { max: -99, min: 99 };
            w.max = Math.max(w.max, d); w.min = Math.min(w.min, d);
            worst.set(st.key, w);
        });
        const chipDelay = (k) => {
            const w = worst.get(k);
            if (!w) return null;
            if (w.max >= 3) return w.max;
            if (w.min <= -1) return w.min;
            return delayMode ? 0 : null;
        };
        const sig = list.map(k => k + ':' + chipDelay(k)).join(',') + '|' + (focus && focus.kind === 'line' ? focus.key : '') + '|' + delayMode;
        if (sig === legendSig) return;
        legendSig = sig;
        const scroll = legend.scrollLeft;
        let html = `<button class="map-chip${!focus || focus.kind !== 'line' ? ' active' : ''}" data-line="">Alle</button>`;
        let busStarted = false;
        list.forEach(k => {
            const isBus = k.startsWith('bus:');
            if (isBus && !busStarted) { busStarted = true; html += '<span class="map-chip-sep" aria-hidden="true"></span>'; }
            const color = colorForKey(k);
            const active = focus && focus.kind === 'line' && focus.key === k;
            const cd = chipDelay(k);
            const ds = delayStyle(cd);
            const dot = ds ? `<span class="chip-delay${ds.dark ? ' dc-dark' : ''}" style="--dc:${ds.c}">${cd === 0 ? '' : ds.txt}</span>` : '';
            const tip = `${isBus ? 'Bus' : 'Straßenbahn'} ${keyShort(k)}${cd > 0 ? ` – bis zu ${cd} Min. Verspätung` : cd < 0 ? ` – bis zu ${-cd} Min. zu früh` : ''}`;
            html += `<button class="map-chip line${isBus ? ' bus' : ''}${darkText(color)}${active ? ' active' : ''}${ds ? ' has-delay' : ''}" data-line="${escapeHtml(k)}" style="--c:${color}" title="${escapeHtml(tip)}">${escapeHtml(keyShort(k))}${dot}</button>`;
        });
        legend.innerHTML = html;
        legend.scrollLeft = scroll;
    }

    function colorForKey(k) {
        const e = lineShapes.get(k);
        if (e && e.meta.color) return e.meta.color;
        for (const st of vehicles.values()) if (st.key === k) return st.data.color;
        return '#64748b';
    }

    // ---------------------------------------------------------
    // Vehicles
    // ---------------------------------------------------------
    // like the real night-line vehicles' displays (N1–N9 only): label flips between line number and symbol every 3 s
    // (one class on the shell, so every marker flips in sync and re-created icons follow along)
    if (!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches)) {
        setInterval(() => {
            if (document.hidden) return;
            const shell = document.querySelector('.map-shell');
            if (shell) shell.classList.toggle('mv-alt');
        }, 3000);
    }

    function makeIcon(v) {
        const group = vehicleGroup(v.type);
        return L.divIcon({
            className: 'mv-icon',
            iconSize: [0, 0],
            html: `<div class="mv mv-${group}${darkText(v.color)}" style="--c:${v.color}">
                      <div class="mv-body"><span class="mv-nose"></span></div>
                      <div class="mv-label">${group === 'train' || v.type === 'fernbus' || !/^N[1-9]$/i.test(String(v.short || v.line || '').replace(/^(Str|Tram|Bus)\s*/i, ''))
                          ? escapeHtml(v.short || v.line)
                          : `<span class="mv-ln">${escapeHtml(v.short || v.line)}</span><i class="mv-sym" aria-hidden="true"></i>`}<span class="mv-delay" hidden></span></div>
                   </div>`,
        });
    }

    function applyDelay(st) {
        const el = st.marker.getElement();
        const root = el && el.querySelector('.mv');
        if (!root) return false;
        const d = st.data.delay;
        const ds = delayStyle(d);
        root.style.setProperty('--dc', ds ? ds.c : '#94a3b8');
        root.classList.toggle('dc-dark', !!(ds && ds.dark));
        root.classList.toggle('mv-late', d != null && d >= 3);
        const pill = root.querySelector('.mv-delay');
        if (pill) {
            const show = ds && (delayMode ? true : delayNotable(d));
            pill.hidden = !show;
            if (show) pill.textContent = ds.txt;
        }
        return true;
    }

    function setLowQuality(on, byUser, ultra) {
        const wasUltra = ultraQ;
        ultraQ = !!on && !!ultra;
        lowQ = !!on;
        if (byUser) {
            // back to "auto" when the choice matches what the device would get anyway
            qualityPref = ultraQ ? 'ultra' : (lowQ === !!autoLow ? 'auto' : (lowQ ? 'low' : 'high'));
            try { localStorage.setItem('map_quality', qualityPref); } catch (e) { /* ignore */ }
        }
        const shell = document.querySelector('.map-shell');
        if (shell) { shell.classList.toggle('map-lq', lowQ); shell.classList.toggle('map-ulq', ultraQ); }
        const btn = $('mapQualityBtn');
        if (btn) {
            btn.classList.toggle('active', lowQ);
            btn.classList.toggle('ultra', ultraQ);
            btn.setAttribute('aria-pressed', lowQ ? 'true' : 'false');
            const label = btn.querySelector('.map-toggle-label');
            if (label) label.textContent = ultraQ ? 'Kartoffel' : 'Sparmodus';
            btn.title = (ultraQ ? 'Ultra-Kartoffelmodus an – nur das Nötigste'
                : lowQ ? 'Sparmodus an – flüssiger auf Handy & Tablet' : 'Sparmodus aus – volle Effekte')
                + ' · lange drücken: Ultra-Kartoffelmodus';
        }
        if (map && tileLayer) {
            if (ultraQ && map.hasLayer(tileLayer)) map.removeLayer(tileLayer);
            if (!ultraQ && !map.hasLayer(tileLayer)) tileLayer.addTo(map);
            map.options.inertia = !ultraQ;
        }
        if (wasUltra !== ultraQ && pollTimer) {
            clearInterval(pollTimer);
            pollTimer = setInterval(() => { if (!document.hidden) poll(); }, ultraQ ? ULTRA_POLL_MS : POLL_MS);
        }
        if (map) {
            map.options.fadeAnimation = !lowQ;
            map.options.markerZoomAnimation = !lowQ;
            map.options.zoomAnimation = !lowQ;
            map._zoomAnimated = !lowQ && !!map._zoomAnimAtInit;   // can only come back if the map was built with it
            if (tileLayer) { tileLayer.options.keepBuffer = lowQ ? 0 : 2; tileLayer.options.updateWhenIdle = lowQ; tileLayer.options.updateWhenZooming = !lowQ; }
            if (updateLabelsFn) updateLabelsFn();
            redrawForQuality();
        }
        if (byUser && window.MVBApp && window.MVBApp.showToast) {
            window.MVBApp.showToast(ultraQ
                ? '🥔 Ultra-Kartoffelmodus: keine Kartenbilder, Fahrzeuge als Punkte, Update alle 30 Sekunden. Nochmal lange drücken zum Beenden.'
                : lowQ
                ? 'Sparmodus an: schlichte Linien, Fahrzeuge springen 1× pro Sekunde, keine Effekte.'
                : 'Volle Qualität an.', 'info');
        }
    }

    // switch everything that is drawn differently in the Sparmodus, right away
    function redrawForQuality() {
        if (!map) return;
        trackLayers.splice(0).forEach(({ layer }) => map.removeLayer(layer));
        if (networkData) drawTracks(networkData);
        lineShapes.forEach(e => { e.layers.forEach(({ layer }) => map.removeLayer(layer)); e.bundled = null; });
        lineShapes.clear();
        if (lastLines.length) drawLineShapes(lastLines);
        if (disr.items.length) { disr.sig = ''; drawDisruptions(disr.items); }
        updateStationVisibility();
        vehicles.forEach(st => { st.root = null; st.body = null; st.angle = null; });
        if (focus) updateFocusGeometry(true);
    }

    function setDelayMode(on) {
        delayMode = !!on;
        try { localStorage.setItem('map_delay_mode', delayMode ? '1' : '0'); } catch (e) { /* ignore */ }
        const shell = document.querySelector('.map-shell');
        if (shell) shell.classList.toggle('map-delaymode', delayMode);
        const btn = $('mapDelayBtn');
        if (btn) { btn.classList.toggle('active', delayMode); btn.setAttribute('aria-pressed', delayMode ? 'true' : 'false'); }
        renderDelayLegend();
        vehicles.forEach(applyDelay);
        legendSig = '';
        rebuildLegend();
    }

    function renderDelayLegend() {
        const box = $('mapDelayLegend');
        if (!box) return;
        box.hidden = !delayMode;
        if (!delayMode || box.childElementCount) return;
        const steps = [
            ['#ec4899', '≤−5'], ['#7c3aed', '−4'], ['#1e3a8a', '−3'], ['#2563eb', '−2'], ['#06b6d4', '−1'],
            ['#16a34a', '±0'], ['#eab308', '+3'], ['#dc2626', '>+5'],
        ];
        box.innerHTML = '<span class="mdl-title">früher</span>' +
            steps.map(([c, t]) => `<span class="mdl-step" style="--dc:${c}">${t}</span>`).join('') +
            '<span class="mdl-title">später</span>';
    }

    function trackPos(track, t) {
        if (!track || !track.length) return null;
        if (t <= track[0][0]) return [track[0][1], track[0][2]];
        for (let i = 1; i < track.length; i++) {
            if (t <= track[i][0]) {
                const a = track[i - 1], b = track[i];
                const f = (t - a[0]) / Math.max(1, b[0] - a[0]);
                return [a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];
            }
        }
        const last = track[track.length - 1];
        return [last[1], last[2]];
    }

    // time on a track whose position is closest to pos (so a refreshed track never pulls a vehicle backwards)
    function nearestTrackTime(track, pos) {
        if (!track || track.length < 2) return { t: 0, d: Infinity };
        const px = pos[1] * M_LON, py = pos[0] * M_LAT;
        let best = { t: 0, d: Infinity };
        for (let i = 1; i < track.length; i++) {
            const a = track[i - 1], b = track[i];
            const ax = a[2] * M_LON, ay = a[1] * M_LAT, bx = b[2] * M_LON, by = b[1] * M_LAT;
            const dx = bx - ax, dy = by - ay, len2 = dx * dx + dy * dy;
            let f = len2 > 0 ? ((px - ax) * dx + (py - ay) * dy) / len2 : 0;
            f = Math.max(0, Math.min(1, f));
            const d = Math.hypot(ax + dx * f - px, ay + dy * f - py);
            if (d < best.d - 0.3) best = { t: a[0] + (b[0] - a[0]) * f, d };
        }
        return best;
    }

    function headingOf(track, t) {
        const p = trackPos(track, t);
        const lastT = track[track.length - 1][0];
        let q = trackPos(track, Math.min(lastT, t + 4000));
        let dx = (q[1] - p[1]) * M_LON, dy = (q[0] - p[0]) * M_LAT;
        if (Math.hypot(dx, dy) < 3) {
            // standing still: look at the direction of the upcoming movement
            q = trackPos(track, Math.min(lastT, t + 15000));
            dx = (q[1] - p[1]) * M_LON; dy = (q[0] - p[0]) * M_LAT;
            if (Math.hypot(dx, dy) < 3) return null;
        }
        return Math.atan2(-dy, dx) * 180 / Math.PI; // screen angle (y down)
    }

    function ingestVehicles(list) {
        const now = performance.now();
        const seen = new Set();
        list.forEach(v => {
            if (!v.id || v.lat == null) return;
            seen.add(v.id);
            const track = (v.track && v.track.length > 1) ? v.track : [[0, v.lat, v.lon]];
            let st = vehicles.get(v.id);
            if (!st) {
                const marker = L.marker([track[0][1], track[0][2]], { icon: makeIcon(v), keyboard: false, riseOnHover: true, bubblingMouseEvents: false });
                st = { marker, data: v, key: lineKeyOf(v), track, t0: now, from: null, fromT: 0, pos: [track[0][1], track[0][2]], angle: null, root: null, body: null };
                marker.on('click', (e) => {
                    if (e.originalEvent) L.DomEvent.stopPropagation(e.originalEvent);
                    focusTrip(st.data.id);
                });
                vehicles.set(v.id, st);
                if (isVisible(st)) marker.addTo(map);
            } else {
                // continue from where the vehicle currently is on the new track (never jump back)
                const near = st.pos ? nearestTrackTime(track, st.pos) : { t: 0, d: Infinity };
                if (near.d < 60) {
                    st.t0 = now - near.t;
                    st.from = near.d > 2 ? st.pos.slice() : null;
                } else {
                    st.t0 = now;
                    st.from = st.pos ? st.pos.slice() : null;
                }
                st.fromT = now;
                st.track = track;
                const iconChanged = st.data.color !== v.color || st.data.short !== v.short;
                st.data = v;
                st.key = lineKeyOf(v);
                if (iconChanged) { st.marker.setIcon(makeIcon(v)); st.root = null; st.body = null; }
            }
            applyDelay(st);
        });
        vehicles.forEach((st, id) => {
            if (!seen.has(id)) {
                const el = st.marker.getElement();
                if (el) el.classList.add('mv-leaving');
                setTimeout(() => map && map.removeLayer(st.marker), 700);
                vehicles.delete(id);
            }
        });
        refreshVehicleVisibility();
        rebuildLegend();
    }

    function isVisible(st) {
        return showVehicles && !!filters[vehicleGroup(st.data.type)];
    }

    function refreshVehicleVisibility() {
        vehicles.forEach(st => {
            const show = isVisible(st);
            if (show && !map.hasLayer(st.marker)) { st.marker.addTo(map); st.root = null; st.body = null; }
            if (!show && map.hasLayer(st.marker)) map.removeLayer(st.marker);
        });
        updateVehicleFocusClasses();
        updateCounts();
    }

    function updateVehicleFocusClasses() {
        vehicles.forEach(st => {
            const el = st.marker.getElement();
            const root = el && el.querySelector('.mv');
            if (!root) return;
            let dim = false, hi = false;
            if (focus && focus.kind === 'line') { hi = st.key === focus.key; dim = !hi; }
            if (focus && focus.kind === 'trip') { hi = st.data.id === focus.id; dim = !hi; }
            root.classList.toggle('mv-dim', dim);
            root.classList.toggle('mv-focus', hi);
            st.marker.setZIndexOffset(hi ? 1000 : 0);
        });
    }

    function updateCounts() {
        let tram = 0, bus = 0, train = 0;
        vehicles.forEach(st => {
            const g = vehicleGroup(st.data.type);
            if (g === 'tram') tram++; else if (g === 'bus') bus++; else train++;
        });
        const c = $('mapCount');
        if (c) c.innerHTML = `<b class="t">${tram}</b> Trams <i>•</i> <b class="b">${bus}</b> Busse${train ? ` <i>•</i> <b class="z">${train}</b> Züge` : ''}`;
        const all = tram + bus + train || 1;
        [['mlpT', tram], ['mlpB', bus], ['mlpZ', train]].forEach(([id, n]) => { const el = $(id); if (el) el.style.flexGrow = String(n / all); });
        const set = (id, n) => { const el = $(id); if (el) el.textContent = n; };
        set('mapCntTram', tram); set('mapCntBus', bus); set('mapCntTrain', train);
    }

    function animate(ts) {
        rafId = requestAnimationFrame(animate);
        if (!visible || !map || document.hidden) return;
        const dtFrame = ts - lastFrame;
        if (dtFrame < (ultraQ ? 4000 : lowQ ? 1000 : 33)) return; // ~30 fps; Sparmodus: vehicles hop once per second
        lastFrame = ts;
        const now = performance.now();
        // low quality: only move what is on screen (plus a margin)
        const view = lowQ ? map.getBounds().pad(0.25) : null;
        vehicles.forEach(st => {
            if (!map.hasLayer(st.marker)) return;
            if (view && st.pos && !view.contains(st.pos)) { st.offscreen = true; return; }
            const elapsed = now - st.t0;
            let p = trackPos(st.track, elapsed);
            if (!p) return;
            if (st.from && now - st.fromT < BLEND_MS) {
                const k = (now - st.fromT) / BLEND_MS;
                const e = k * k * (3 - 2 * k);
                p = [st.from[0] + (p[0] - st.from[0]) * e, st.from[1] + (p[1] - st.from[1]) * e];
            }
            // the heading is needed in every mode – without it a tram keeps its old angle and drives sideways
            const target = st.track.length > 1 ? headingOf(st.track, elapsed) : null;
            if (target != null) {
                if (st.angle == null) st.angle = target;
                else if (lowQ) {
                    // Sparmodus: hops once a second, so snap straight to the new heading (U-turns only if they persist)
                    const delta = ((target - st.angle + 540) % 360) - 180;
                    if (Math.abs(delta) > 135) { if (!st.flipSince) st.flipSince = now; } else st.flipSince = 0;
                    if (!st.flipSince || now - st.flipSince > 2500) st.angle = target;
                } else {
                    // shortest way round + smoothing: no more spinning
                    const delta = ((target - st.angle + 540) % 360) - 180;
                    // a sudden U-turn is usually a data hiccup: only accept it if it persists
                    if (Math.abs(delta) > 135) {
                        if (!st.flipSince) st.flipSince = now;
                    } else st.flipSince = 0;
                    if (!st.flipSince || now - st.flipSince > 2500) {
                        const maxStep = 160 * Math.min(100, dtFrame) / 1000; // max 160°/s
                        const step = delta * Math.min(1, dtFrame / 280);
                        st.angle += Math.max(-maxStep, Math.min(maxStep, step));
                    }
                }
            }
            st.pos = p;
            st.marker.setLatLng(p);
            if (!st.body) {
                const el = st.marker.getElement();
                st.body = el && el.querySelector('.mv-body');
                if (st.body) applyDelay(st);
                if (st.body && focus) updateVehicleFocusClasses();
            }
            if (st.body) {
                st.body.style.transform = st.angle != null ? `translate(-50%, -50%) rotate(${st.angle.toFixed(1)}deg)` : '';
                st.body.classList.toggle('stopped', st.angle == null);
            }
        });
        if (focus && ts - lastFocusTick > (lowQ ? 3000 : 500)) {
            lastFocusTick = ts;
            updateFocusGeometry(false);
        }
    }

    /* Leaflet must know the real size of its box – otherwise clicks land beside markers/controls
       (happened after tab changes, rotating the phone or the stats drawer) */
    function watchSize() {
        const box = map && map.getContainer();
        if (!box || !('ResizeObserver' in window)) return;
        let t = null;
        new ResizeObserver(() => {
            clearTimeout(t);
            t = setTimeout(() => { if (map && box.offsetWidth && box.offsetHeight) map.invalidateSize({ pan: false }); }, 80);
        }).observe(box);
    }

    async function poll() {
        const ctl = 'AbortController' in window ? new AbortController() : null;
        const killer = ctl ? setTimeout(() => ctl.abort(), 15000) : null;      // a hanging request must not block anything
        try {
            const res = await fetch(`${opts.apiBase}/radar`, ctl ? { signal: ctl.signal } : undefined);
            const data = await res.json();
            if (!res.ok || !Array.isArray(data.vehicles)) throw new Error(data.error || `HTTP ${res.status}`);
            ingestVehicles(data.vehicles);
            if ($('mapStatusBtn')) $('mapStatusBtn').classList.remove('err');
            const t = new Date().toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
            lastRadarText = `live · aktualisiert ${t}`;
            refreshStatus();
            if (focus && focus.kind === 'line') loadLineTrips();
            if (focus && focus.kind === 'trip' && !vehicles.has(focus.id)) renderFocusCard();
        } catch (e) {
            console.warn('Radar-Fehler:', e);
            setStatus('Live-Positionen gerade nicht erreichbar – neuer Versuch…', false);
            if ($('mapStatusBtn')) $('mapStatusBtn').classList.add('err');
        } finally {
            if (killer) clearTimeout(killer);
        }
    }

    async function startPolling() {
        stopPolling();
        await poll();
        pollTimer = setInterval(() => { if (!document.hidden) poll(); }, ultraQ ? ULTRA_POLL_MS : POLL_MS);
        if (!rafId) rafId = requestAnimationFrame(animate);
        loadLineShapes();
        loadDisruptions();
    }

    // ---------------------------------------------------------
    // Live-Daten panel: opens by itself when zoomed all the way out (× closes it until the next time)
    // ---------------------------------------------------------
    const livePanel = { open: false, pinned: false };
    function setLivePanel(open, pinned) {
        const p = $('mapLivePanel'), b = $('mapStatusBtn');
        livePanel.open = open;
        livePanel.pinned = open && !!pinned;
        if (p) p.hidden = !open;
        if (b) { b.setAttribute('aria-expanded', String(open)); b.classList.toggle('active', open); }
    }
    function livePanelForZoom() {
        if (!map) return;
        const out = map.getZoom() <= map.getMinZoom() + 0.01;
        if (out && !livePanel.open && !livePanel.closed) setLivePanel(true, false);
        else if (!out) { livePanel.closed = false; if (livePanel.open) setLivePanel(false); }
    }

    // ---------------------------------------------------------
    // Your position on the map (blue dot), while the map is open
    // ---------------------------------------------------------
    const me = { watch: null, marker: null, ring: null, pos: null, fly: false };
    function drawMe(lat, lon, acc) {
        me.pos = [lat, lon];
        if (!me.marker) {
            me.ring = L.circle(me.pos, { radius: acc, color: '#3b82f6', weight: 1, opacity: 0.35, fillColor: '#3b82f6', fillOpacity: 0.1, interactive: false }).addTo(map);
            me.marker = L.marker(me.pos, {
                icon: L.divIcon({ className: 'map-me-icon', html: '<span class="map-me-pulse"></span><span class="map-me-dot"></span>', iconSize: [22, 22], iconAnchor: [11, 11] }),
                keyboard: false, zIndexOffset: 2000, title: 'Du bist hier',
            }).addTo(map);
        } else {
            me.marker.setLatLng(me.pos);
            me.ring.setLatLng(me.pos).setRadius(acc);
        }
        if (me.fly) { me.fly = false; map.flyTo(me.pos, Math.max(map.getZoom(), 16), { duration: 0.9 }); }
    }
    const toast = (m) => { if (window.MVBApp && window.MVBApp.showToast) window.MVBApp.showToast(m, 'warning'); };
    function startMe(fly, lowAcc) {
        if (!map) return;
        if (!navigator.geolocation) { if (fly) toast('Dein Gerät kann keinen Standort bestimmen.'); return; }
        if (fly) {
            if (me.pos) map.flyTo(me.pos, Math.max(map.getZoom(), 16), { duration: 0.9 });
            else me.fly = true;
        }
        if (me.watch != null) return;
        const loc = $('mapLocateBtn');
        if ((fly || me.fly) && loc && !me.pos) loc.classList.add('spinning');
        let got = false;
        me.watch = navigator.geolocation.watchPosition(p => {
            got = true;
            if (loc) { loc.classList.remove('spinning'); loc.classList.add('active'); }
            drawMe(p.coords.latitude, p.coords.longitude, Math.min(p.coords.accuracy || 30, 1500));
        }, (e) => {
            const denied = e && e.code === 1;
            if (got && !denied) return;                       // a hiccup while following: keep the last dot
            if (loc) loc.classList.remove('spinning');
            stopMe();
            if (!denied && !lowAcc) { startMe(false, true); if (me.fly) return; }   // no GPS fix (e.g. PC): try Wi-Fi/network position
            if (fly || me.fly) {
                me.fly = false;
                toast(denied ? 'Standortzugriff ist blockiert – bitte in den Einstellungen des Browsers für diese Seite erlauben.'
                    : 'Dein Standort konnte gerade nicht bestimmt werden.');
            }
        }, { enableHighAccuracy: !lowAcc, maximumAge: lowAcc ? 60000 : 10000, timeout: lowAcc ? 30000 : 15000 });
    }
    function stopMe() {
        if (me.watch != null && navigator.geolocation) navigator.geolocation.clearWatch(me.watch);
        me.watch = null;
    }
    // show the dot when the map opens: right away if allowed, and the very first time the browser may ask once
    function autoMe() {
        const asked = (() => { try { return localStorage.getItem('map_me_asked') === '1'; } catch (e) { return true; } })();
        const ask = () => { try { localStorage.setItem('map_me_asked', '1'); } catch (e) { /* ignore */ } if (visible && !document.hidden) startMe(false); };
        if (!navigator.permissions || !navigator.permissions.query) { if (!asked) ask(); else startMe(false); return; }
        navigator.permissions.query({ name: 'geolocation' }).then(p => {
            if (p.state === 'granted') { if (visible && !document.hidden) startMe(false); }
            else if (p.state === 'prompt' && !asked) ask();
        }).catch(() => { if (!asked) ask(); });
    }
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) stopMe();
        else if (visible && map) autoMe();
    });

    function stopPolling() {
        if (disr.timer) clearTimeout(disr.timer);
        disr.timer = null;
        if (pollTimer) clearInterval(pollTimer);
        pollTimer = null;
        if (shapesTimer) clearTimeout(shapesTimer);
        shapesTimer = null;
    }

    // ---------------------------------------------------------
    // Trips (real route of a single vehicle)
    // ---------------------------------------------------------
    async function getTrip(id, force) {
        const hit = tripCache.get(id);
        if (hit && !force && Date.now() - hit.ts < TRIP_TTL_MS) return hit;
        if (tripLoading.has(id)) return tripLoading.get(id);
        const pr = (async () => {
            try {
                const res = await fetch(`${opts.apiBase}/trip?jid=${encodeURIComponent(id)}`);
                const trip = await res.json();
                if (!res.ok || trip.error) throw new Error(trip.error || `HTTP ${res.status}`);
                const entry = { ts: Date.now(), trip, prep: prepTrip(trip) };
                tripCache.set(id, entry);
                return entry;
            } finally {
                tripLoading.delete(id);
            }
        })();
        tripLoading.set(id, pr);
        return pr;
    }

    function prepTrip(trip) {
        let pts = (trip.shape && trip.shape.length > 1) ? trip.shape : null;
        const stops = trip.stops || [];
        let approx = false;
        if (!pts) {
            pts = stops.filter(s => s.lat).map(s => [s.lat, s.lon]);
            stops.forEach((s, i) => { s.shapeIdx = i; });
            approx = true;
        }
        const sh = prepShape(pts);
        // along-distance of each stop
        stops.forEach(s => {
            if (s.shapeIdx != null && s.shapeIdx < pts.length) s.along = sh.cum[s.shapeIdx];
        });
        // colour runs (a trip may change its line number on the way)
        const runs = [];
        const withIdx = stops.filter(s => s.along != null);
        for (let i = 0; i < withIdx.length - 1; i++) {
            const s = withIdx[i];
            const last = runs[runs.length - 1];
            if (last && last.short === s.short) { last.to = withIdx[i + 1].along; last.toStop = withIdx[i + 1]; }
            else runs.push({ short: s.short, line: s.line, color: s.color || trip.color, from: s.along, to: withIdx[i + 1].along, fromStop: s, toStop: withIdx[i + 1] });
        }
        if (!runs.length) runs.push({ short: trip.short, line: trip.line, color: trip.color, from: 0, to: sh.total, fromStop: stops[0], toStop: stops[stops.length - 1] });
        runs[0].from = 0;
        runs[runs.length - 1].to = sh.total;
        const changes = [];
        for (let i = 1; i < runs.length; i++) {
            changes.push({ stop: runs[i].fromStop, from: runs[i - 1], to: runs[i] });
        }
        return { sh, runs, changes, approx, hint: null };
    }

    // where on its trip is the vehicle right now?
    function tripProgress(entry, st) {
        const { sh } = entry.prep;
        if (!st || !st.pos || sh.pts.length < 2) return null;
        const stops = entry.trip.stops || [];
        let lo = 0, hi = sh.pts.length - 2;
        if (entry.prep.hint != null) {
            lo = entry.prep.hint - 6;
            hi = entry.prep.hint + 400;
        } else {
            const passed = stops.filter(s => s.passed && s.shapeIdx != null);
            const next = stops.find(s => !s.passed && s.shapeIdx != null);
            if (passed.length) lo = passed[passed.length - 1].shapeIdx - 2;
            if (next) hi = next.shapeIdx + 2;
        }
        let pr = project(sh, st.pos, lo, hi);
        if (!pr || pr.d > 150) {
            const full = project(sh, st.pos, 0, sh.pts.length - 2);
            if (full && (!pr || full.d < pr.d)) pr = full;
        }
        if (!pr) return null;
        entry.prep.hint = pr.i;
        pr.frac = sh.total ? pr.along / sh.total : 0;
        return pr;
    }

    function runGradient(prep) {
        const total = prep.sh.total || 1;
        if (prep.runs.length < 2) return prep.runs[0] ? prep.runs[0].color : '#888';
        const parts = [];
        prep.runs.forEach((r, i) => {
            const a = (r.from / total) * 100, b = (r.to / total) * 100;
            parts.push(`${r.color} ${i === 0 ? 0 : (a + 1.5).toFixed(1)}%`);
            parts.push(`${r.color} ${i === prep.runs.length - 1 ? 100 : (b - 1.5).toFixed(1)}%`);
        });
        return `linear-gradient(90deg, ${parts.join(', ')})`;
    }

    // ---------------------------------------------------------
    // Focus modes
    // ---------------------------------------------------------
    function setMapFocusClass() {
        const shell = document.querySelector('.map-shell');
        if (!shell) return;
        shell.classList.toggle('mf-line', !!focus && focus.kind === 'line');
        shell.classList.toggle('mf-trip', !!focus && focus.kind === 'trip');
    }

    function clearFocus(keepCard) {
        if (!focus) return;
        if (focus.refreshTimer) clearTimeout(focus.refreshTimer);
        if (focus.group) map.removeLayer(focus.group);
        if (focus.markGroup) map.removeLayer(focus.markGroup);
        focus = null;
        setMapFocusClass();
        applyAllStyles();
        updateVehicleFocusClasses();
        updateStationVisibility();
        rebuildLegend();
        if (!keepCard) hideFocusCard();
    }

    function newFocus(f) {
        clearFocus(true);
        focus = Object.assign({ group: L.layerGroup().addTo(map), markGroup: L.layerGroup().addTo(map) }, f);
        setMapFocusClass();
        applyAllStyles();
        updateVehicleFocusClasses();
        updateStationVisibility();
        rebuildLegend();
    }

    // ---------- line focus ----------
    function setLineFocus(key) {
        if (!key) { clearFocus(); return; }
        if (focus && focus.kind === 'line' && focus.key === key) { clearFocus(); return; }
        newFocus({ kind: 'line', key, tails: new Map(), contLayers: new Map(), changeMarks: new Map() });
        const e = lineShapes.get(key);
        (e && e.meta.changes || []).forEach(ch => addChangeMarker(ch.id, ch.lat, ch.lon, ch.from, ch.fromColor, ch.to, ch.toColor, ch.stop));
        renderFocusCard();
        loadLineTrips();
    }

    function lineVehicles() {
        if (!focus || focus.kind !== 'line') return [];
        return [...vehicles.values()].filter(st => st.key === focus.key);
    }

    async function loadLineTrips() {
        if (!focus || focus.kind !== 'line') return;
        const myFocus = focus;
        const list = lineVehicles().filter(st => {
            const hit = tripCache.get(st.data.id);
            return !hit || Date.now() - hit.ts > TRIP_TTL_MS;
        });
        let idx = 0;
        const worker = async () => {
            while (idx < list.length && focus === myFocus) {
                const st = list[idx++];
                try {
                    await getTrip(st.data.id);
                } catch (e) { /* ignore single failures */ }
                if (focus === myFocus) { drawLineTripExtras(); renderFocusCard(); }
            }
        };
        await Promise.all([worker(), worker(), worker()]);
    }

    function addChangeMarker(id, lat, lon, from, fromColor, to, toColor, stopName) {
        if (!focus || lat == null || focus.changeMarks?.has(id)) return;
        const html = `<div class="mf-chg" title="Linienwechsel an ${escapeHtml(stopName)}">
            <span class="mf-chg-b${darkText(fromColor)}" style="background:${fromColor}">${escapeHtml(from)}</span>
            <svg viewBox="0 0 24 24" width="12" height="12"><path d="M7 7h11l-3-3M17 17H6l3 3" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
            <span class="mf-chg-b${darkText(toColor)}" style="background:${toColor}">${escapeHtml(to)}</span>
        </div>`;
        const m = L.marker([lat, lon], {
            pane: 'focusMarks', interactive: false, keyboard: false,
            icon: L.divIcon({ className: 'mf-chg-icon', iconSize: [0, 0], html }),
        }).addTo(focus.markGroup);
        if (focus.changeMarks) focus.changeMarks.set(id, m);
        else (focus.changeList = focus.changeList || []).push(m);
    }

    // continuation of Linienwechsler (other-line parts of the trips) + change markers
    function drawLineTripExtras() {
        if (!focus || focus.kind !== 'line') return;
        const s = zoomScale();
        const short = keyShort(focus.key);
        lineVehicles().forEach(st => {
            const hit = tripCache.get(st.data.id);
            if (!hit) return;
            const { prep } = hit;
            prep.runs.forEach(r => {
                if (r.short === short) return;
                const id = `${r.short}|${r.fromStop?.name}|${r.toStop?.name}`;
                if (focus.contLayers.has(id)) return;
                const pts = ptsBetween(prep.sh, r.from, r.to);
                if (pts.length < 2) return;
                const casing = L.polyline(pts, { pane: 'focusLow', interactive: false, color: palette().casing, weight: 7 * s, opacity: 0.85, lineCap: 'round' });
                const line = L.polyline(pts, { pane: 'focusLow', interactive: false, color: r.color, weight: 4 * s, opacity: 0.95, dashArray: `${8 * s} ${7 * s}`, lineCap: 'butt' });
                focus.group.addLayer(casing);
                focus.group.addLayer(line);
                focus.contLayers.set(id, [casing, line]);
            });
            prep.changes.forEach(ch => {
                const id = `${ch.from.short}>${ch.to.short}@${ch.stop?.name}`;
                if (ch.stop) addChangeMarker(id, ch.stop.lat, ch.stop.lon, ch.from.short, ch.from.color, ch.to.short, ch.to.color, ch.stop.name);
            });
        });
    }

    // progress tails ("comet") behind every vehicle of the focused line
    function updateLineTails(restyle) {
        const s = zoomScale();
        const alive = new Set();
        lineVehicles().forEach(st => {
            const hit = tripCache.get(st.data.id);
            if (!hit || !map.hasLayer(st.marker)) return;
            const pr = tripProgress(hit, st);
            if (!pr) return;
            st.progress = pr.frac;
            st.progressAlong = pr.along;
            alive.add(st.data.id);
            let tail = focus.tails.get(st.data.id);
            if (!tail) {
                tail = [0.18, 0.4, 0.75].map(op => L.polyline([], { pane: 'focusHigh', interactive: false, lineCap: 'round', lineJoin: 'round', opacity: op }));
                tail.forEach(l => focus.group.addLayer(l));
                focus.tails.set(st.data.id, tail);
                restyle = true;
            }
            const len = 700;
            const cuts = [pr.along - len, pr.along - len * 0.6, pr.along - len * 0.25, pr.along];
            tail.forEach((l, i) => {
                l.setLatLngs(ptsBetween(hit.prep.sh, Math.max(0, cuts[i]), Math.max(0, cuts[i + 1])));
                if (restyle) l.setStyle({ color: st.data.color, weight: (6 + i * 2.2) * s });
            });
        });
        focus.tails.forEach((tail, id) => {
            if (!alive.has(id)) { tail.forEach(l => focus.group.removeLayer(l)); focus.tails.delete(id); }
        });
    }

    // ---------- trip focus ----------
    async function focusTrip(id) {
        const st = vehicles.get(id);
        if (!st) return;
        newFocus({ kind: 'trip', id, key: st.key, entry: null, loading: true, error: null, layers: null });
        renderFocusCard();
        try {
            const entry = await getTrip(id, true);
            if (!focus || focus.kind !== 'trip' || focus.id !== id) return;
            focus.entry = entry;
            focus.loading = false;
            buildTripLayers();
        } catch (e) {
            if (!focus || focus.id !== id) return;
            focus.loading = false;
            focus.error = 'Linienweg dieser Fahrt gerade nicht abrufbar.';
        }
        renderFocusCard();
        panToVehicle(id);
        // refresh the trip (delays, cancellations) every 45 s while focused
        const myFocus = focus;
        const refresh = async () => {
            if (focus !== myFocus) return;
            try {
                const entry = await getTrip(id, true);
                if (focus !== myFocus) return;
                entry.prep.hint = focus.entry ? focus.entry.prep.hint : null;
                focus.entry = entry;
                buildTripLayers();
                renderFocusCard();
            } catch (e) { /* keep old data */ }
            if (focus === myFocus) myFocus.refreshTimer = setTimeout(refresh, 45000);
        };
        if (focus) focus.refreshTimer = setTimeout(refresh, 45000);
    }

    // free part of the map (not covered by the top bar / focus card)
    function freeArea() {
        const size = map.getSize();
        const shell = map.getContainer().getBoundingClientRect();
        const bar = document.querySelector('.map-topbar');
        const card = $('mapFocus');
        let top = 20, bottom = size.y - 60, right = size.x - 20;
        if (bar) top = bar.getBoundingClientRect().bottom - shell.top + 12;
        if (card && !card.hidden) {
            const r = card.getBoundingClientRect();
            if (isMobile()) bottom = r.top - shell.top - 12;
            else right = r.left - shell.left - 12;
        }
        if (bottom - top < 80) bottom = top + 80;
        return L.bounds([20, top], [Math.max(60, right), bottom]);
    }

    function panToVehicle(id) {
        const st = vehicles.get(id);
        if (!st || !st.pos) return;
        const free = freeArea();
        const pt = map.latLngToContainerPoint(st.pos);
        const inner = L.bounds(free.min.add([20, 20]), free.max.subtract([20, 20]));
        if (inner.contains(pt)) return;
        const target = free.getCenter();
        map.panBy([pt.x - target.x, pt.y - target.y], { animate: true, duration: 0.6 });
    }

    function fitTrip(remainingOnly) {
        if (!focus || !focus.entry) return;
        const st = vehicles.get(focus.id);
        const { sh } = focus.entry.prep;
        const pr = st ? tripProgress(focus.entry, st) : null;
        const pts = remainingOnly && pr ? ptsBetween(sh, Math.max(0, pr.along - 200), sh.total) : sh.pts;
        if (pts.length < 2) return;
        map.flyToBounds(L.latLngBounds(pts), { paddingTopLeft: [30, 90], paddingBottomRight: isMobile() ? [30, 300] : [390, 70], duration: 0.8, maxZoom: 16 });
    }

    function buildTripLayers() {
        if (!focus || focus.kind !== 'trip' || !focus.entry) return;
        focus.group.clearLayers();
        focus.markGroup.clearLayers();
        const { prep, trip } = focus.entry;
        const p = palette();
        focus.layers = prep.runs.map(r => {
            const done = L.polyline([], { pane: 'focusLow', interactive: false, color: r.color, opacity: 0.5, lineCap: 'round', lineJoin: 'round' });
            const casing = L.polyline([], { pane: 'focusHigh', interactive: false, color: p.casing, opacity: 1, lineCap: 'round', lineJoin: 'round' });
            const line = L.polyline([], { pane: 'focusHigh', interactive: false, color: r.color, opacity: 1, lineCap: 'round', lineJoin: 'round' });
            const mid = L.polyline([], { pane: 'focusHigh', interactive: false, color: p.casing, opacity: 1, lineCap: 'round', lineJoin: 'round' });
            const flow = L.polyline([], { pane: 'focusHigh', interactive: false, color: '#ffffff', opacity: 0.9, lineCap: 'butt', className: 'mf-flow' });
            [done, casing, line, mid, flow].forEach(l => focus.group.addLayer(l));
            return { r, done, casing, line, mid, flow };
        });
        // stops
        focus.stopMarks = (trip.stops || []).filter(s => s.lat).map((s, i, arr) => {
            const terminus = i === arr.length - 1;
            const m = L.circleMarker([s.lat, s.lon], { pane: 'focusMarks', radius: terminus ? 7 : 4.5, weight: terminus ? 3 : 2.2, color: s.color || trip.color, fillColor: '#fff', fillOpacity: 1, bubblingMouseEvents: false });
            m.bindTooltip(`<div class="map-tip"><strong>${escapeHtml(s.name)}</strong><div class="mf-tip-time">${escapeHtml(s.rt || s.time || '')}${s.delay > 0 ? ` <b class="late">+${s.delay}</b>` : ''}</div></div>`, {
                direction: 'top', offset: [0, -6], className: 'map-tooltip', opacity: 1, permanent: terminus,
            });
            m.addTo(focus.markGroup);
            return { s, m, terminus };
        });
        prep.changes.forEach(ch => {
            if (ch.stop) addChangeMarker(`c${ch.stop.name}`, ch.stop.lat, ch.stop.lon, ch.from.short, ch.from.color, ch.to.short, ch.to.color, ch.stop.name);
        });
        updateFocusGeometry(true);
    }

    function updateTripGeometry(restyle) {
        const { prep } = focus.entry;
        const st = vehicles.get(focus.id);
        const pr = st ? tripProgress(focus.entry, st) : null;
        const cut = pr ? pr.along : 0;
        focus.progress = pr;
        const s = zoomScale();
        const isBus = vehicleGroup(focus.entry.trip.type) === 'bus';
        const p = palette();
        focus.layers.forEach(({ r, done, casing, line, mid, flow }) => {
            const a = r.from, b = r.to;
            done.setLatLngs(ptsBetween(prep.sh, a, Math.min(b, cut)));
            const rem = ptsBetween(prep.sh, Math.max(a, cut), b);
            casing.setLatLngs(rem);
            line.setLatLngs(rem);
            mid.setLatLngs(rem);
            flow.setLatLngs(rem);
            if (restyle) {
                done.setStyle({ weight: 4 * s, dashArray: `${0.1} ${9 * s}`, opacity: 0.75 });
                casing.setStyle({ weight: 14 * s, color: p.casing });
                line.setStyle({ weight: 10 * s });
                if (isBus) {
                    // road: kerbs in line colour, asphalt, moving white centre markings
                    mid.setStyle({ weight: 7 * s, color: p.asphalt });
                    flow.setStyle({ weight: 1.3 * s, color: p.mark, dashArray: `${5 * s} ${11 * s}` });
                } else {
                    // track: two rails, sleepers running along the remaining route
                    mid.setStyle({ weight: 4.4 * s, color: p.casing });
                    flow.setStyle({ weight: 12.5 * s, color: r.color, opacity: 0.5, dashArray: `${2 * s} ${14 * s}` });
                }
            }
        });
        // passed / upcoming stops
        let nextFound = false;
        (focus.stopMarks || []).forEach(({ s: stop, m, terminus }) => {
            const passed = stop.along != null ? stop.along < cut - 15 : stop.passed;
            const isNext = !passed && !nextFound;
            if (isNext) nextFound = true;
            const state = passed ? 'p' : isNext ? 'n' : 'u';
            if (m._mfState === state && !restyle) return;
            m._mfState = state;
            if (passed) m.setStyle({ color: '#9aa4ae', fillColor: palette().casing, radius: 3.2, weight: 1.6, opacity: 0.8 });
            else m.setStyle({ color: stop.color || focus.entry.trip.color, fillColor: '#fff', radius: terminus ? 7 : isNext ? 6.5 : 4.5, weight: terminus ? 3 : isNext ? 3.2 : 2.2, opacity: 1 });
            if (isNext && !terminus) { m.unbindTooltip(); m.bindTooltip(`<div class="map-tip"><small>Nächster Halt</small><strong>${escapeHtml(stop.name)}</strong></div>`, { permanent: true, direction: 'right', offset: [8, 0], className: 'map-tooltip mf-next-tip', opacity: 1 }); }
            else if (!terminus && m.getTooltip()?.options.permanent) {
                m.unbindTooltip();
                m.bindTooltip(`<div class="map-tip"><strong>${escapeHtml(stop.name)}</strong><div class="mf-tip-time">${escapeHtml(stop.rt || stop.time || '')}</div></div>`, { direction: 'top', offset: [0, -6], className: 'map-tooltip', opacity: 1 });
            }
        });
    }

    let lastCardRender = 0;
    function updateFocusGeometry(restyle) {
        if (!focus) return;
        if (focus.kind === 'trip' && focus.entry && focus.layers) updateTripGeometry(restyle);
        if (focus.kind === 'line') {
            updateLineTails(restyle);
            if (restyle) {
                const s = zoomScale();
                focus.contLayers.forEach(([casing, line]) => {
                    casing.setStyle({ weight: 7 * s, color: palette().casing });
                    line.setStyle({ weight: 4 * s, dashArray: `${8 * s} ${7 * s}` });
                });
            }
        }
        const now = performance.now();
        if (now - lastCardRender > 2500) renderFocusCard();
    }

    // ---------------------------------------------------------
    // Focus card (side panel / bottom sheet)
    // ---------------------------------------------------------
    function isMobile() { return window.matchMedia('(max-width: 720px)').matches; }

    function createFocusCard() {
        const shell = document.querySelector('.map-shell');
        if (!shell || $('mapFocus')) return;
        const card = document.createElement('div');
        card.id = 'mapFocus';
        card.className = 'map-focus';
        card.hidden = true;
        shell.appendChild(card);
        L.DomEvent.disableClickPropagation(card);
        L.DomEvent.disableScrollPropagation(card);
        card.addEventListener('click', (e) => {
            const btn = e.target.closest('[data-act]');
            if (!btn) return;
            const act = btn.dataset.act;
            if (act === 'close') clearFocus();
            else if (act === 'trip') focusTrip(btn.dataset.id);
            else if (act === 'fit') fitTrip(false);
            else if (act === 'line') setLineFocus(btn.dataset.key);
            else if (act === 'journey') openJourney(focus && focus.id);
        });
    }

    function hideFocusCard() {
        const card = $('mapFocus');
        if (card) { card.hidden = true; card.innerHTML = ''; card._html = ''; }
    }

    function openJourney(id) {
        const st = vehicles.get(id);
        const d = st ? st.data : null;
        if (!d || typeof opts.onOpenJourney !== 'function') return;
        opts.onOpenJourney({ journey_id: d.id, line: d.line, direction: d.direction, time: '', delay: d.delay || 0, lineColor: d.color });
    }

    function delayHtml(delay) {
        const ds = delayStyle(delay);
        if (!ds) return '';
        if (delay === 0) return '<span class="mf-delay ok">pünktlich</span>';
        return `<span class="mf-delay dyn${ds.dark ? ' dc-dark' : ''}" style="--dc:${ds.c}">${ds.txt}</span>`;
    }

    const closeBtn = '<button class="mf-close" data-act="close" aria-label="Fokus schließen"><svg viewBox="0 0 24 24" width="16" height="16"><path d="M6 6l12 12M18 6L6 18" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg></button>';

    function renderFocusCard() {
        const card = $('mapFocus');
        if (!card) return;
        lastCardRender = performance.now();
        if (!focus) { hideFocusCard(); return; }
        const html = focus.kind === 'trip' ? tripCardHtml() : lineCardHtml();
        card.hidden = false;
        if (card._html === html) return;
        card._html = html;
        const scroll = card._focusRef === focus ? card.scrollTop : 0;
        card._focusRef = focus;
        card.innerHTML = html;
        card.scrollTop = scroll;
    }

    function tripCardHtml() {
        const st = vehicles.get(focus.id);
        const v = st ? st.data : null;
        const color = v ? v.color : '#64748b';
        const head = `<div class="mf-head">
            <span class="mf-badge${darkText(color)}" style="background:${color}">${escapeHtml(v ? (v.short || v.line) : '?')}</span>
            <div class="mf-title"><small>${v ? (v.type === 'fernbus' ? 'Fernbus' : vehicleGroup(v.type) === 'bus' ? 'Bus' : vehicleGroup(v.type) === 'tram' ? 'Straßenbahn' : 'Zug') + ' · Richtung' : 'Fahrt'}</small><strong>${escapeHtml(v ? v.direction : '')}</strong></div>
            ${closeBtn}</div>`;
        if (!v) return head + '<p class="mf-empty">Dieses Fahrzeug hat die Fahrt beendet.</p>';
        const ftsHtml = ftsLine(v.id);
        if (focus.loading) return head + ftsHtml + '<div class="mf-loading"><span class="mf-spin"></span>Linienweg wird geladen…</div>';
        if (focus.error || !focus.entry) return head + ftsHtml + `<p class="mf-empty">${escapeHtml(focus.error || 'Keine Daten')}</p>`;

        const { trip, prep } = focus.entry;
        const pr = focus.progress || tripProgress(focus.entry, st);
        const pct = pr ? Math.round(pr.frac * 100) : 0;
        const cut = pr ? pr.along : 0;
        const stops = trip.stops || [];
        const upcoming = stops.filter(s => (s.along != null ? s.along >= cut - 15 : !s.passed));
        const passedCount = stops.length - upcoming.length;
        const next = upcoming[0];
        const first = stops[0], last = stops[stops.length - 1];
        const ticks = prep.changes.map(ch => `<span class="mf-tick" style="left:${(ch.to.from / (prep.sh.total || 1) * 100).toFixed(1)}%" title="Linienwechsel ${escapeHtml(ch.from.short)} → ${escapeHtml(ch.to.short)}"></span>`).join('');
        const changeNotes = prep.changes.map(ch => {
            const before = ch.to.from > cut;
            return `<div class="mf-change-note">
                <svg viewBox="0 0 24 24" width="16" height="16"><path d="M7 7h11l-3-3M17 17H6l3 3" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>
                <span>${before ? 'Wechselt' : 'Wechselte'} an <b>${escapeHtml(ch.stop.name)}</b> von
                <span class="mf-mini${darkText(ch.from.color)}" style="background:${ch.from.color}">${escapeHtml(ch.from.short)}</span> zu
                <span class="mf-mini${darkText(ch.to.color)}" style="background:${ch.to.color}">${escapeHtml(ch.to.short)}</span>
                ${before ? `– weiter bis ${escapeHtml(ch.to.toStop?.name || last.name)}` : ''}</span></div>`;
        }).join('');
        let prevShort = null;
        const rows = upcoming.map((s, i) => {
            const changed = prevShort != null && s.short !== prevShort;
            prevShort = s.short;
            return `<li class="mf-stop${i === 0 ? ' next' : ''}${s.cancelled ? ' cancelled' : ''}" style="--sc:${s.color || color}">
                <span class="mf-stop-time">${escapeHtml(s.rt || s.time)}</span>
                <span class="mf-stop-dot"></span>
                <span class="mf-stop-name">${escapeHtml(s.name)}${changed ? ` <span class="mf-mini${darkText(s.color)}" style="background:${s.color}">ab hier ${escapeHtml(s.short)}</span>` : ''}</span>
                ${s.delay ? delayHtml(s.delay) : ''}</li>`;
        }).join('');
        return head + ftsHtml + `
            <div class="mf-progress">
                <div class="mf-bar" style="--grad:${runGradient(prep)}">
                    <div class="mf-rest" style="left:${pct}%"></div>${ticks}
                    <span class="mf-pos" style="left:${pct}%;--c:${color}"></span>
                </div>
                <div class="mf-ends"><span><b>${escapeHtml(first?.name)}</b>${escapeHtml(first?.rt || first?.time || '')}</span><span class="mf-pct">${pct} %</span><span><b>${escapeHtml(last?.name)}</b>${escapeHtml(last?.rt || last?.time || '')}</span></div>
            </div>
            ${next ? `<div class="mf-next"><small>Nächster Halt</small><strong>${escapeHtml(next.name)}</strong><span>${escapeHtml(next.rt || next.time)} ${delayHtml(next.delay != null ? next.delay : v.delay)}</span></div>` : ''}
            ${changeNotes}
            <div class="mf-scroll">
                ${passedCount ? `<div class="mf-passed">${passedCount} ${passedCount === 1 ? 'Halt' : 'Halte'} bereits gefahren</div>` : ''}
                <ol class="mf-stops">${rows}</ol>
            </div>
            ${prep.approx ? '<p class="mf-hint">Genauer Linienweg nicht verfügbar – Verbindung zwischen den Halten vereinfacht.</p>' : ''}
            <div class="mf-actions">
                <button class="mf-btn" data-act="journey">Live-Verlauf</button>
                <button class="mf-btn ghost" data-act="fit">Ganze Fahrt</button>
                ${st.key ? `<button class="mf-btn ghost" data-act="line" data-key="${escapeHtml(st.key)}">Linie ${escapeHtml(keyShort(st.key))}</button>` : ''}
                ${['tram', 'bus', 'sev'].includes(v.type) ? `<a class="mf-btn ghost" href="/Fahrtenschreiber?line=${encodeURIComponent(v.short || '')}&trip=${encodeURIComponent(v.id)}">Wagen eintragen</a>` : ''}
            </div>`;
    }

    function lineCardHtml() {
        const key = focus.key;
        const short = keyShort(key);
        const color = colorForKey(key);
        const isBus = key.startsWith('bus:');
        const list = lineVehicles();
        const head = `<div class="mf-head">
            <span class="mf-badge${darkText(color)}" style="background:${color}">${escapeHtml(short)}</span>
            <div class="mf-title"><small>${isBus ? 'Buslinie' : 'Straßenbahnlinie'}</small><strong>${list.length ? `${list.length} ${list.length === 1 ? 'Fahrzeug' : 'Fahrzeuge'} unterwegs` : 'gerade kein Fahrzeug unterwegs'}</strong></div>
            ${closeBtn}</div>`;
        // changes known for this line (from line shapes + fetched trips)
        const changes = new Map();
        const e = lineShapes.get(key);
        (e && e.meta.changes || []).forEach(ch => changes.set(`${ch.from}>${ch.to}@${ch.stop}`, ch));
        list.forEach(st => {
            const hit = tripCache.get(st.data.id);
            if (hit) hit.prep.changes.forEach(ch => changes.set(`${ch.from.short}>${ch.to.short}@${ch.stop.name}`, { from: ch.from.short, to: ch.to.short, fromColor: ch.from.color, toColor: ch.to.color, stop: ch.stop.name }));
        });
        const changeHtml = changes.size ? `<div class="mf-changes"><small>Linienwechsel</small>${[...changes.values()].map(ch => `
            <div class="mf-change-note compact"><span class="mf-mini${darkText(ch.fromColor)}" style="background:${ch.fromColor}">${escapeHtml(ch.from)}</span>
            <svg viewBox="0 0 24 24" width="14" height="14"><path d="M7 7h11l-3-3M17 17H6l3 3" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
            <span class="mf-mini${darkText(ch.toColor)}" style="background:${ch.toColor}">${escapeHtml(ch.to)}</span><span>an <b>${escapeHtml(ch.stop)}</b></span></div>`).join('')}</div>` : '';
        const sorted = list.slice().sort((a, b) => (a.data.direction || '').localeCompare(b.data.direction || '') || (b.progress || 0) - (a.progress || 0));
        const rows = sorted.map(st => {
            const hit = tripCache.get(st.data.id);
            const pct = st.progress != null && hit ? Math.round(st.progress * 100) : null;
            const grad = hit ? runGradient(hit.prep) : st.data.color;
            const ticks = hit ? hit.prep.changes.map(ch => `<span class="mf-tick" style="left:${(ch.to.from / (hit.prep.sh.total || 1) * 100).toFixed(1)}%"></span>`).join('') : '';
            return `<button class="mf-veh" data-act="trip" data-id="${escapeHtml(st.data.id)}">
                <div class="mf-veh-top"><strong>→ ${escapeHtml(st.data.direction || '—')}</strong>${delayHtml(st.data.delay)}</div>
                <div class="mf-bar small${pct == null ? ' loading' : ''}" style="--grad:${grad}">
                    <div class="mf-rest" style="left:${pct == null ? 0 : pct}%"></div>${ticks}
                    ${pct == null ? '' : `<span class="mf-pos" style="left:${pct}%;--c:${st.data.color}"></span>`}
                </div>
                <div class="mf-veh-sub"><span>${st.data.nextStop ? `nächster Halt: ${escapeHtml(st.data.nextStop.replace('Magdeburg, ', ''))}` : ''}</span><span>${pct == null ? '…' : pct + ' %'}</span></div>
            </button>`;
        }).join('');
        return head + changeHtml + `<div class="mf-scroll"><div class="mf-vehs">${rows || '<p class="mf-empty">Sobald ein Fahrzeug dieser Linie unterwegs ist, erscheint es hier.</p>'}</div></div>
            <p class="mf-hint">Leuchtspur = bisher gefahrener Weg · Tippe ein Fahrzeug für seinen restlichen Linienweg.</p>`;
    }

    // ---------------------------------------------------------
    // Controls
    // ---------------------------------------------------------
    function wireControls() {
        document.querySelectorAll('.map-toggle').forEach(btn => {
            const key = btn.dataset.group;
            btn.classList.toggle('active', !!filters[key]);
            btn.setAttribute('aria-pressed', filters[key] ? 'true' : 'false');
            btn.addEventListener('click', () => {
                filters[key] = !filters[key];
                btn.classList.toggle('active', filters[key]);
                btn.setAttribute('aria-pressed', filters[key] ? 'true' : 'false');
                refreshVehicleVisibility();
                applyLineStyles();
                rebuildLegend();
            });
        });
        const vBtn = $('mapVehBtn');
        if (vBtn) {
            const sync = () => {
                vBtn.classList.toggle('active', showVehicles);
                vBtn.setAttribute('aria-pressed', String(showVehicles));
                const shell = vBtn.closest('.map-shell');
                if (shell) shell.classList.toggle('map-no-veh', !showVehicles);
            };
            sync();
            vBtn.addEventListener('click', () => {
                showVehicles = !showVehicles;
                try { localStorage.setItem('map_vehicles', showVehicles ? 'on' : 'off'); } catch (e) { /* ignore */ }
                sync();
                refreshVehicleVisibility();
            });
        }
        const dBtn = $('mapDelayBtn');
        if (dBtn) dBtn.addEventListener('click', () => setDelayMode(!delayMode));
        const qBtn = $('mapQualityBtn');
        if (qBtn) {
            // tap: Sparmodus on/off · long press: Ultra-Kartoffelmodus on/off
            let pressTimer = null, longDone = false;
            const cancel = () => { clearTimeout(pressTimer); pressTimer = null; qBtn.classList.remove('pressing'); };
            qBtn.addEventListener('pointerdown', (e) => {
                if (e.button > 0) return;
                longDone = false;
                qBtn.classList.add('pressing');
                pressTimer = setTimeout(() => {
                    pressTimer = null;
                    longDone = true;
                    qBtn.classList.remove('pressing');
                    if (navigator.vibrate) { try { navigator.vibrate(30); } catch (err) { /* ignore */ } }
                    setLowQuality(true, true, !ultraQ);
                }, 650);
            });
            ['pointerup', 'pointerleave', 'pointercancel'].forEach(ev => qBtn.addEventListener(ev, cancel));
            qBtn.addEventListener('contextmenu', (e) => e.preventDefault());
            qBtn.addEventListener('click', (e) => {
                if (longDone) { longDone = false; e.preventDefault(); return; }
                setLowQuality(!lowQ, true);
            });
        }
        setLowQuality(lowQ, false, ultraQ);
        setDelayMode(delayMode);
        const legend = $('mapLegend');
        if (legend) enableLegendDrag(legend);
        if (legend) legend.addEventListener('click', (e) => {
            const chip = e.target.closest('.map-chip');
            if (!chip) return;
            const key = chip.dataset.line || null;
            if (!key) { clearFocus(); return; }
            setLineFocus(key);
        });
        const fs = $('mapFullscreenBtn');
        if (fs) fs.addEventListener('click', () => {
            const shell = document.querySelector('.map-shell');
            shell.classList.toggle('fullscreen');
            document.body.classList.toggle('map-fullscreen', shell.classList.contains('fullscreen'));
            setTimeout(() => map.invalidateSize(), 250);
        });
        const loc = $('mapLocateBtn');
        if (loc) loc.addEventListener('click', () => startMe(true));
        const sx = $('mapLiveClose');
        if (sx) sx.addEventListener('click', () => { livePanel.closed = true; setLivePanel(false); });
        map.on('zoomend', livePanelForZoom);
        const home = $('mapHomeBtn');
        if (home) home.addEventListener('click', () => map.flyTo(CENTER, 13, { duration: 0.8 }));
        window.addEventListener('keydown', (e) => {
            if (e.key !== 'Escape' || !visible) return;
            if (focus) { clearFocus(); return; }
            const shell = document.querySelector('.map-shell.fullscreen');
            if (shell) { shell.classList.remove('fullscreen'); document.body.classList.remove('map-fullscreen'); setTimeout(() => map.invalidateSize(), 250); }
        });
    }

    // Line chips: drag sideways with the mouse, scroll with the wheel, fade at the edges
    function enableLegendDrag(el) {
        let down = false, moved = false, startX = 0, startScroll = 0, pid = null;
        const updateEdges = () => {
            const max = el.scrollWidth - el.clientWidth;
            el.classList.toggle('can-left', el.scrollLeft > 2);
            el.classList.toggle('can-right', el.scrollLeft < max - 2);
        };
        el.addEventListener('pointerdown', (e) => {
            if (e.pointerType !== 'mouse' || e.button !== 0) return; // touch scrolls natively
            down = true; moved = false; startX = e.clientX; startScroll = el.scrollLeft; pid = e.pointerId;
        });
        el.addEventListener('pointermove', (e) => {
            if (!down) return;
            const dx = e.clientX - startX;
            if (!moved && Math.abs(dx) > 5) {
                moved = true;
                el.classList.add('dragging');
                try { el.setPointerCapture(pid); } catch (err) { /* ignore */ }
            }
            if (moved) el.scrollLeft = startScroll - dx;
        });
        const end = () => {
            if (!down) return;
            down = false;
            el.classList.remove('dragging');
            try { el.releasePointerCapture(pid); } catch (err) { /* ignore */ }
            if (moved) {
                // swallow the click that follows a drag, so dragging doesn't select a line
                const stop = (ev) => { ev.stopPropagation(); ev.preventDefault(); };
                el.addEventListener('click', stop, { capture: true, once: true });
                setTimeout(() => el.removeEventListener('click', stop, { capture: true }), 50);
            }
        };
        el.addEventListener('pointerup', end);
        el.addEventListener('pointercancel', end);
        el.addEventListener('wheel', (e) => {
            if (el.scrollWidth <= el.clientWidth) return;
            const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
            if (!d) return;
            e.preventDefault();
            el.scrollLeft += d;
        }, { passive: false });
        el.addEventListener('scroll', updateEdges, { passive: true });
        window.addEventListener('resize', updateEdges);
        new MutationObserver(updateEdges).observe(el, { childList: true });
        updateEdges();
    }

    // ---------------------------------------------------------
    // Public API
    // ---------------------------------------------------------
    LiveMap.init = function (o) {
        opts = o || {};
        setLowQuality(lowQ, false, ultraQ);
    };
    LiveMap.isLowQuality = () => lowQ;

    LiveMap.show = async function () {
        visible = true;
        setStatus('Karte wird geladen…', true);
        try {
            L = await loadLeaflet();
        } catch (e) {
            setStatus('Kartenbibliothek konnte nicht geladen werden (Internet?)', false);
            return;
        }
        if (!visible) return;
        if (!map) {
            createMap();
            wireControls();
            watchSize();
        } else {
            // map already there: don't cover it with the loading veil again
            setStatus(lastRadarText || 'Live-Positionen werden geladen…', false);
        }
        setTimeout(() => map.invalidateSize(), 60);
        autoMe();
        livePanelForZoom();
        setTimeout(applyFocus, 150);
        await loadNetwork();
        if (!visible) return;
        startPolling();
    };

    // back to the app / tab: fetch the Verkehrsmelder state right away instead of waiting for the timer
    document.addEventListener('visibilitychange', () => { if (!document.hidden && visible && map) loadDisruptions(); });

    LiveMap.hide = function () {
        visible = false;
        stopPolling();
        stopMe();
    };

    LiveMap.focusTrip = (id) => focusTrip(id);
    LiveMap.panTo = (lat, lon, zoom) => { if (map) map.setView([lat, lon], zoom || map.getZoom()); };
    LiveMap.loadLeaflet = loadLeaflet;
    // zoom to an area (e.g. a disruption from the Meldungen tab); waits until the map exists
    let pendingFocus = null;
    function applyFocus() {
        if (!map || !pendingFocus) return;
        const pts = pendingFocus; pendingFocus = null;
        if (pts.length === 1) map.setView(pts[0], 16);
        else map.fitBounds(L.latLngBounds(pts), { padding: [60, 60], maxZoom: 17 });
    }
    LiveMap.focusArea = (pts) => {
        if (!pts || !pts.length) return;
        pendingFocus = pts;
        if (map) setTimeout(applyFocus, 120);
    };
    LiveMap.focusLine = (key) => setLineFocus(key);

    LiveMap.setTheme = function (t) {
        const wasWings = theme === 'wings';
        theme = t || 'light';
        if (wasWings !== (theme === 'wings') && map && disr.items) drawDisruptions(disr.items);
        const shell = document.querySelector('.map-shell');
        if (shell) shell.setAttribute('data-theme', theme);
        if (tileLayer) tileLayer.setUrl(tileUrl('base'));
        if (labelLayer) labelLayer.setUrl(tileUrl('labels'));

        applyAllStyles();
        if (focus && focus.kind === 'trip') buildTripLayers();
    };

    window.LiveMap = LiveMap;
})();
