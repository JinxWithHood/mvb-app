/* ============================================================
   Magdeburg Mobil — Verbindungssuche (Fahrplan-Tab)
   - "Nach"-Feld, Abfahrt/Ankunft, früher/später, Live-Aktualisierung
   - Daten: /api/routes (bahn.de bundesweit, NASA als Ersatz)
   - "Fahrt verfolgen": kompletter Linienverlauf jeder Teilstrecke
   ============================================================ */
(function () {
    'use strict';

    const RECENT_KEY = 'mvb_recent_routes';
    const SAVED_KEY = 'mvb_saved_conns';
    const SAVED_MAX = 30;
    const SEARCH_KEY = 'mvb_saved_searches';
    const SEARCH_MAX = 20;
    const RECENT_MAX = 12;
    const REFRESH_MS = 60000;
    const TYPE_NAMES = {
        tram: 'Straßenbahn', bus: 'Bus', sev: 'Ersatzverkehr', sbahn: 'S-Bahn', ubahn: 'U-Bahn',
        regional: 'Regionalzug', express: 'Fernverkehr', ferry: 'Fähre', hsb: 'Harzer Schmalspurbahn',
    };

    let A = null;               // window.MVBApp
    let destStation = null;
    const VIA_MAX = 2;
    const VIA_STAYS = [0, 5, 10, 15, 20, 30, 45, 60, 90, 120];
    let vias = [];              // [{ station, text, stay }] – Zwischenhalte, in Reihenfolge
    const viaRows = [];
    let timeMode = 'dep';
    let state = { conns: [], earlier: null, later: null, params: null, source: null, from: null, to: null, notice: null };
    let expanded = new Set();
    let reqSeq = 0;
    let refreshTimer = null;
    let lastLoadedAt = 0;

    const $ = (id) => document.getElementById(id);
    const esc = (s) => (A ? A.escapeHtml(s == null ? '' : String(s)) : String(s == null ? '' : s));

    // ------------------------------------------------------------------
    // Formatting
    // ------------------------------------------------------------------
    function fmtDur(min) {
        min = Math.max(0, Math.round(min || 0));
        if (min < 60) return `${min} Min`;
        const h = Math.floor(min / 60), m = min % 60;
        return m ? `${h} Std ${m} Min` : `${h} Std`;
    }

    function fmtTransfers(n) {
        if (!n) return 'Direkt';
        return `${n} Umstieg${n > 1 ? 'e' : ''}`;
    }

    const euro = (n) => Number(n).toLocaleString('de-DE', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + '\u00a0€';
    const hasExpress = (c) => (c.legs || []).some((l) => l.kind === 'transit' && l.type === 'express');
    function priceTitle(c) {
        const p = c.price;
        if (p.source === 'tarif') return `${p.ticket} · ${p.tariff} · per App ${euro(p.app)}`;
        if (p.source === 'insa') return `${p.fromPrice ? 'günstigstes Angebot: ' : ''}${p.ticket}${p.tariff && !p.fromPrice ? ' · ' + p.tariff : ''} · Tarifauskunft INSA`;
        return p.partial ? 'Preis für einen Teil der Strecke' : 'Normalpreis 2. Klasse laut bahn.de';
    }
    function priceBox(c) {
        const p = c.price;
        let title, sub = [], warn = '';
        if (p.source === 'tarif') {
            title = `${p.ticket} · ${euro(p.amount)}`;
            sub.push(p.tariff, `per App ${euro(p.app)}`);
            if (p.child) sub.push(`Kind ${euro(p.child)}`);
            sub.push(`gilt ${p.valid} Min${p.ticket === 'Kurzstrecke' ? ', nur MVB, bis zur 3. Haltestelle' : ''}`);
            if (p.tooLong) warn = 'Die Fahrt dauert länger als die Gültigkeit – eventuell eine Tageskarte nehmen.';
        } else if (p.source === 'insa' && p.fromPrice) {
            title = `${fmtPrice(p)}`;
            sub.push(`günstigstes Angebot: ${p.ticket}`, 'Tarifauskunft INSA');
        } else if (p.source === 'insa') {
            title = `${p.ticket} · ${fmtPrice(p)}`;
            if (p.tariff) sub.push(p.tariff);
            if (p.desc) sub.push(p.desc);
            if (p.child) sub.push(`Kind ${euro(p.child)}`);
            sub.push('Tarifauskunft INSA');
        } else {
            title = `${p.partial ? 'Teilpreis' : 'Normalpreis'} · ${fmtPrice(p)}`;
            sub.push('2. Klasse laut bahn.de');
        }
        const express = hasExpress(c);
        const alt = c.dticket ? 'oder mit <br><b>Deutschlandticket</b>' : (express ? '<span class="rp-no">nicht mit <br>Deutschlandticket</span>' : '');
        const opts = (p.options || []).filter((o) => !(o.name === p.ticket && o.amount === p.amount));
        const more = opts.length ? `<details class="rp-more"><summary>${p.fromPrice ? 'Weitere Angebote' : 'Weitere Fahrkarten'} (${opts.length})</summary><ul>${opts.map((o) =>
            `<li><span>${esc(o.name)}${o.desc ? `<small>${esc(o.desc)}</small>` : ''}</span><b>${o.amount != null ? esc(euro(o.amount)) : ''}</b></li>`).join('')}</ul></details>` : '';
        return `<div class="route-price">
                <span class="rp-ico" aria-hidden="true"><svg class="ico"><use href="#i-ticket"/></svg></span>
                <div class="rp-main"><strong>${esc(title)}</strong>
                  <span>${esc(sub.join(' · '))}</span>
                  ${warn ? `<span class="rp-warn">${esc(warn)}</span>` : ''}
                </div>
                <span class="rp-alt">${alt}</span>${more}</div>`;
    }
    function fmtPrice(p) {
        if (!p || p.amount == null) return '';
        return `${p.partial ? 'ab ' : ''}${euro(p.amount)}`;
    }

    function shortName(n) {
        return (n || '').replace(/^Magdeburg,\s*/, '').replace(/,\s*Magdeburg$/, '');
    }

    function timeHtml(pt, big) {
        if (!pt) return '';
        const cls = big ? 'rt-time big' : 'rt-time';
        if (pt.cancelled) return `<span class="${cls} cancelled"><s>${esc(pt.planned)}</s></span>`;
        if (pt.rt && pt.rt !== pt.planned) {
            const late = (pt.delay || 0) > 0;
            return `<span class="${cls}"><s class="rt-planned">${esc(pt.planned)}</s><span class="rt-actual ${late ? 'late' : 'early'}">${esc(pt.rt)}</span></span>`;
        }
        return `<span class="${cls}${pt.rt ? ' ontime' : ''}">${esc(pt.planned)}</span>`;
    }

    function delayTag(pt) {
        if (!pt) return '';
        if (pt.cancelled) return '<span class="rt-tag bad">fällt aus</span>';
        if (pt.delay == null) return '';
        if (pt.delay >= 3) return `<span class="rt-tag warn">+${pt.delay} Min</span>`;
        if (pt.delay > 0) return `<span class="rt-tag mild">+${pt.delay}</span>`;
        if (pt.delay < 0) return `<span class="rt-tag early">${pt.delay}</span>`;
        return '<span class="rt-tag ok">pünktlich</span>';
    }

    function platformTag(pt) {
        if (!pt || !pt.platform) return '';
        const changed = pt.rtPlatform && pt.rtPlatform !== pt.platform;
        const label = /^[A-Za-z]$/.test(pt.platform) ? 'Steig' : 'Gl.';
        return changed
            ? `<span class="plat-tag changed" title="Gleiswechsel">${label} ${esc(pt.rtPlatform)} <s>${esc(pt.platform)}</s></span>`
            : `<span class="plat-tag">${label} ${esc(pt.platform)}</span>`;
    }

    function lineBadge(leg, small) {
        const dark = A && A.getLuminance(leg.color) > 180;
        const round = leg.type === 'bus' || leg.type === 'sev';
        return `<span class="rl-badge${small ? ' small' : ''}${dark ? ' dark-text' : ''}${round ? ' round' : ''}" style="background:${esc(leg.color)}">${esc(leg.label || leg.line)}</span>`;
    }

    function minutesUntil(iso) {
        if (!iso) return null;
        const t = new Date(iso).getTime();
        if (isNaN(t)) return null;
        return Math.round((t - Date.now()) / 60000);
    }

    // ------------------------------------------------------------------
    // Recent routes
    // ------------------------------------------------------------------
    function getRecent() {
        try {
            const l = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]');
            return Array.isArray(l) ? l.filter(r => r && r.from && r.to && r.from.name && r.to.name) : [];
        } catch (e) { return []; }
    }

    function rememberRoute(from, to) {
        if (!from || !to) return;
        const key = (r) => `${r.from.name}→${(r.via || []).map(v => v.name).join('→')}→${r.to.name}`;
        const entry = { from: { id: from.id, name: from.name, kind: from.kind }, to: { id: to.id, name: to.name, kind: to.kind } };
        const vs = activeVias();
        if (vs.length) entry.via = vs.map(v => ({ id: v.station.id, name: v.station.name, kind: v.station.kind, stay: v.stay }));
        entry.at = Date.now();
        entry.opts = optionsSnapshot();
        const list = [entry, ...getRecent().filter(r => key(r) !== key(entry))].slice(0, RECENT_MAX);
        try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)); } catch (e) { /* ignore */ }
        renderRecent();
    }

    function renderRecent() {
        let wrap = $('quickRoutes');
        const anchor = $('quickStations');
        if (!wrap && anchor) {
            wrap = document.createElement('div');
            wrap.id = 'quickRoutes';
            wrap.className = 'quick-stations quick-routes only-routes';
            wrap.setAttribute('aria-label', 'Letzte Strecken');
            anchor.parentNode.insertBefore(wrap, anchor.nextSibling);
        }
        if (!wrap) return;
        renderSearchChips(anchor);
        const list = getRecent().slice(0, 5);
        wrap.hidden = list.length === 0;
        wrap.innerHTML = list.length ? '<span class="quick-stations-label"><svg class="ico" aria-hidden="true"><use href="#i-route"/></svg>Strecken</span>' : '';
        list.forEach(r => {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'quick-station-chip route-chip';
            const viaTxt = (r.via || []).length ? ` · über ${(r.via || []).map(v => shortName(v.name)).join(', ')}` : '';
            b.textContent = `${shortName(r.from.name)} → ${shortName(r.to.name)}${viaTxt}`;
            b.title = `${r.from.name} → ${r.to.name}${viaTxt}`;
            b.addEventListener('click', () => {
                A.setCurrentStation(r.from);
                setDest(r.to);
                setVias((r.via || []).map(v => ({ station: { id: v.id, name: v.name, kind: v.kind }, text: v.name, stay: v.stay || 0 })));
                A.submit();
            });
            wrap.appendChild(b);
        });
    }

    // ------------------------------------------------------------------
    // Form state
    // ------------------------------------------------------------------
    function hasDestination() {
        const di = $('destInput');
        return !!(di && di.value.trim());
    }

    function setDest(st) {
        destStation = st || null;
        const di = $('destInput');
        if (di) di.value = st ? st.name : '';
        const cl = $('clearDest');
        if (cl) cl.hidden = !st;
        updateMode();
    }

    function updateMode() {
        const form = $('form-departures');
        if (form) form.classList.toggle('has-dest', hasDestination());
    }

    function setTimeMode(mode) {
        timeMode = mode === 'arr' ? 'arr' : 'dep';
        document.querySelectorAll('#timeModeGroup .plan-seg-btn').forEach(b => {
            const on = b.dataset.timemode === timeMode;
            b.classList.toggle('active', on);
            b.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
    }

    async function resolveDest() {
        const di = $('destInput');
        const text = di ? di.value.trim() : '';
        if (!text) return null;
        if (destStation && destStation.name === text) return destStation;
        const st = await A.resolveStationFromText(text);
        if (st) setDest(st);
        return st;
    }

    // ------------------------------------------------------------------
    // Zwischenhalte ("über")
    // ------------------------------------------------------------------
    const stayLabel = (m) => !m ? 'Kein Aufenthalt' : (m < 60 ? `${m} Min Aufenthalt` : (m === 90 ? '1½ Std Aufenthalt' : `${m / 60} Std Aufenthalt`));
    const activeVias = () => vias.filter(v => v.station && v.station.name);
    const resultsShown = () => !!(state.params && hasDestination());

    function createViaRow(i) {
        const row = document.createElement('div');
        row.className = 'via-row search-field';
        row.dataset.i = String(i);
        row.hidden = true;
        row.innerHTML = `
            <div class="via-head">
                <label class="field-label" for="viaInput${i}">Über <span class="via-step">Zwischenhalt ${i + 1}</span></label>
                <div class="via-tools">
                    <button type="button" class="via-tool via-move" title="Reihenfolge tauschen" aria-label="Zwischenhalt ${i + 1} ${i ? 'nach oben' : 'nach unten'}"><svg class="ico" aria-hidden="true"><use href="#i-up"/></svg></button>
                    <button type="button" class="via-tool via-remove" title="Zwischenhalt entfernen" aria-label="Zwischenhalt ${i + 1} entfernen"><svg class="ico" aria-hidden="true"><use href="#i-x"/></svg></button>
                </div>
            </div>
            <div class="input-wrapper via-wrap">
                <span class="via-ico" aria-hidden="true"><svg class="ico"><use href="#i-via"/></svg><b>${i + 1}</b></span>
                <input type="text" id="viaInput${i}" class="widget-input" placeholder="Haltestelle, über die du fahren willst…" autocomplete="off" enterkeyhint="search"
                       aria-label="Zwischenhalt ${i + 1}" aria-autocomplete="list" aria-controls="viaSug${i}" aria-expanded="false">
                <ul id="viaSug${i}" class="suggestions-list" role="listbox" aria-label="Vorschläge für Zwischenhalt ${i + 1}" hidden></ul>
            </div>
            <div class="via-opts">
                <label class="via-stay"><svg class="ico" aria-hidden="true"><use href="#i-clock"/></svg>
                    <select aria-label="Aufenthalt am Zwischenhalt ${i + 1}">${VIA_STAYS.map(m => `<option value="${m}">${stayLabel(m)}</option>`).join('')}</select>
                </label>
                <span class="via-note">Wird garantiert angefahren</span>
            </div>`;
        const input = row.querySelector('input');
        const sug = row.querySelector('.suggestions-list');
        A.setupAutocomplete(input, sug, null, (st) => pickVia(Number(row.dataset.i), st), () => A.submit());
        input.addEventListener('input', () => {
            const v = vias[Number(row.dataset.i)];
            if (!v) return;
            v.text = input.value;
            if (v.station && input.value.trim() !== v.station.name) v.station = null;
            row.classList.toggle('picked', !!v.station);
        });
        row.querySelector('select').addEventListener('change', (e) => {
            const v = vias[Number(row.dataset.i)];
            if (!v) return;
            v.stay = parseInt(e.target.value, 10) || 0;
            renderVias();
            if (resultsShown() && v.station) search();
        });
        row.querySelector('.via-remove').addEventListener('click', () => removeVia(Number(row.dataset.i)));
        row.querySelector('.via-move').addEventListener('click', () => moveVia());
        return row;
    }

    function ensureViaRows() {
        const list = $('viaList');
        if (!list || viaRows.length) return;
        for (let i = 0; i < VIA_MAX; i++) {
            const r = createViaRow(i);
            list.appendChild(r);
            viaRows.push(r);
        }
    }

    function renderVias() {
        ensureViaRows();
        viaRows.forEach((row, i) => {
            const v = vias[i];
            row.hidden = !v;
            if (!v) return;
            const input = row.querySelector('input');
            if (document.activeElement !== input) input.value = v.station ? v.station.name : (v.text || '');
            row.querySelector('select').value = String(v.stay || 0);
            row.querySelector('.via-move').hidden = vias.length < 2;
            row.classList.toggle('picked', !!v.station);
            row.classList.toggle('has-stay', !!v.stay);
            row.querySelector('.via-note').textContent = v.stay
                ? `Mind. ${v.stay < 60 ? v.stay + ' Min' : (v.stay === 90 ? '1½ Std' : v.stay / 60 + ' Std')} vor Ort, dann geht's weiter`
                : 'Wird garantiert angefahren';
        });
        const add = $('viaAddBtn'), hint = $('viaAddHint'), block = $('viaBlock');
        if (add) add.hidden = vias.length >= VIA_MAX;
        if (hint) hint.textContent = vias.length ? 'noch 1 möglich' : 'bis zu 2';
        if (block) block.classList.toggle('has-vias', vias.length > 0);
    }

    function setVias(list) {
        vias = (list || []).slice(0, VIA_MAX).map(v => ({ station: v.station || null, text: v.text || (v.station && v.station.name) || '', stay: v.stay || 0 }));
        renderVias();
    }

    function addVia() {
        if (vias.length >= VIA_MAX) return;
        vias.push({ station: null, text: '', stay: 0 });
        renderVias();
        const row = viaRows[vias.length - 1];
        row.classList.remove('enter'); void row.offsetWidth; row.classList.add('enter');
        setTimeout(() => row.querySelector('input').focus(), 30);
    }

    function removeVia(i) {
        const had = vias[i] && vias[i].station;
        vias.splice(i, 1);
        renderVias();
        if (had && resultsShown()) search();
    }

    function moveVia() {
        if (vias.length < 2) return;
        vias.reverse();
        renderVias();
        viaRows.forEach(r => { r.classList.remove('moved'); void r.offsetWidth; r.classList.add('moved'); });
        if (resultsShown() && activeVias().length === 2) search();
    }

    function pickVia(i, st) {
        if (!vias[i]) vias[i] = { station: null, text: '', stay: 0 };
        vias[i].station = st;
        vias[i].text = st ? st.name : '';
        const sug = viaRows[i] && viaRows[i].querySelector('.suggestions-list');
        if (sug) { sug.hidden = true; viaRows[i].querySelector('input').setAttribute('aria-expanded', 'false'); }
        renderVias();
        if (resultsShown()) search();
    }

    /* Resolve typed but not picked vias, drop empty rows, refuse duplicates. false = stop the search. */
    async function resolveVias(from, to) {
        const before = vias.length;
        vias = vias.filter(v => (v.station && v.station.name) || (v.text || '').trim());
        if (vias.length !== before) renderVias();
        for (let i = 0; i < vias.length; i++) {
            const v = vias[i];
            if (!v.station) {
                const st = await A.resolveStationFromText(v.text.trim());
                if (!st) {
                    A.showToast(`Zwischenhalt „${v.text.trim()}“ nicht gefunden – wähle ihn am besten aus der Liste`, 'warning');
                    viaRows[i].querySelector('input').focus();
                    return false;
                }
                v.station = st;
                v.text = st.name;
            }
        }
        renderVias();
        const same = (a, b) => a && b && (String(a.id || '') && String(a.id) === String(b.id) || a.name === b.name);
        for (let i = 0; i < vias.length; i++) {
            const st = vias[i].station;
            if (same(st, from) || same(st, to)) {
                A.showToast(`„${shortName(st.name)}“ ist schon ${same(st, from) ? 'Start' : 'Ziel'} – als Zwischenhalt brauchst du einen anderen Halt`, 'warning');
                viaRows[i].querySelector('input').focus();
                return false;
            }
        }
        if (vias.length === 2 && same(vias[0].station, vias[1].station)) {
            A.showToast('Zweimal derselbe Zwischenhalt 🙃', 'warning');
            return false;
        }
        return true;
    }

    function viaSummary() {
        const vs = activeVias();
        return vs.length ? `über ${vs.map(v => shortName(v.station.name)).join(', ')}` : '';
    }

    // ------------------------------------------------------------------
    // Search
    // ------------------------------------------------------------------
    function buildParams(page) {
        const s = window.MVBSettings ? window.MVBSettings.get() : null;
        const from = A.getCurrentStation();
        const to = destStation;
        const dt = A.getDateTime();
        const p = new URLSearchParams();
        p.set('from', from.id || '');
        p.set('fromName', from.name || '');
        p.set('to', to.id || '');
        p.set('toName', to.name || '');
        if (dt.date) p.set('date', dt.date);
        if (dt.time) p.set('time', dt.time);
        if (timeMode === 'arr') p.set('arrive', '1');
        if (s) {
            const modes = Object.keys(s.modes).filter(k => s.modes[k]);
            if (modes.length && modes.length < Object.keys(s.modes).length) p.set('modes', modes.join(','));
            if (s.maxChanges >= 0) p.set('maxChanges', String(s.maxChanges));
            if (s.minChange > 0) p.set('minChange', String(s.minChange));
            if (s.dticket) p.set('dticket', '1');
            if (s.bike) p.set('bike', '1');
        }
        activeVias().forEach(v => {
            p.append('via', v.station.id || '');
            p.append('viaName', v.station.name || '');
            p.append('viaStay', String(v.stay || 0));
        });
        if (page) p.set('page', page);
        return p;
    }

    async function search(opts) {
        opts = opts || {};
        const page = opts.page || null;
        const silent = !!opts.silent;
        const from = A.getCurrentStation();
        if (!from || !from.name) {
            A.showToast('Bitte gib einen Startpunkt ein', 'warning');
            return;
        }
        if (!page && !silent) {
            const to = await resolveDest();
            if (!to) {
                A.showToast('Ziel nicht gefunden – wähle es am besten aus der Liste', 'warning');
                const di = $('destInput');
                if (di) di.focus();
                return;
            }
            if (String(to.id) === String(from.id)) {
                A.showToast('Start und Ziel sind gleich 🙃', 'warning');
                return;
            }
            if (!(await resolveVias(from, to))) return;
        }
        if (!destStation) return;

        const params = page ? state.params : buildParams(null);
        const query = page ? new URLSearchParams(params) : params;
        if (page) query.set('page', page);
        const seq = ++reqSeq;

        const list = $('routesList'), loading = $('routesLoading'), empty = $('routesEmpty');
        if (!page && !silent) {
            expanded.clear();
            if (opts.expandKey) expanded.add(opts.expandKey);
            list.innerHTML = '';
            empty.hidden = true;
            loading.hidden = false;
            $('routesEarlier').hidden = true;
            $('routesLater').hidden = true;
            setMeta(`${shortName(from.name)} → ${shortName(destStation.name)}`, 'Suche läuft…');
        }
        const moreBtn = page ? (opts.dir === 'earlier' ? $('routesEarlier') : $('routesLater')) : null;
        if (moreBtn) { moreBtn.disabled = true; moreBtn.classList.add('loading'); }

        try {
            const res = await fetch(`${A.apiBase}/routes?${query.toString()}`);
            let data = null;
            try { data = await res.json(); } catch (e) { data = null; }
            if (seq !== reqSeq && !page) return;
            if (!res.ok || !data || data.error) {
                throw new Error((data && data.error) || 'Verbindungssuche gerade nicht möglich');
            }
            const incoming = Array.isArray(data.connections) ? data.connections : [];
            if (page) {
                const known = new Set(state.conns.map(c => c.key));
                const fresh = incoming.filter(c => !known.has(c.key));
                if (opts.dir === 'earlier') {
                    state.conns = fresh.concat(state.conns);
                    state.earlier = data.earlier;
                } else {
                    state.conns = state.conns.concat(fresh);
                    state.later = data.later;
                }
                if (!fresh.length) A.showToast(opts.dir === 'earlier' ? 'Keine früheren Verbindungen gefunden' : 'Keine weiteren Verbindungen gefunden', 'info');
            } else {
                state = {
                    conns: incoming, earlier: data.earlier, later: data.later, params,
                    source: data.source, from: data.from, to: data.to, notice: data.notice || null,
                    viaNone: data.viaNone || null, via: activeVias().map(v => ({ name: v.station.name, stay: v.stay })),
                    search: {
                        from: { id: from.id, name: from.name, kind: from.kind },
                        to: { id: destStation.id, name: destStation.name, kind: destStation.kind },
                        via: activeVias().map(v => ({ id: v.station.id, name: v.station.name, kind: v.station.kind, stay: v.stay || 0 })),
                        params: params.toString(),
                        opts: optionsSnapshot(),
                    },
                };
                if (!silent) rememberRoute(from, destStation);
                updateSaveSearchBtn();
            }
            lastLoadedAt = Date.now();
            render();
            scheduleRefresh();
            if (opts.expandKey) {
                const hit = [...document.querySelectorAll('#routesList .route-card')].find(el => el.dataset.key === opts.expandKey);
                if (hit) setTimeout(() => hit.scrollIntoView({ behavior: 'smooth', block: 'start' }), 120);
                else A.showToast('Die gespeicherte Fahrt ist nicht mehr im Fahrplan – hier die Verbindungen um diese Zeit', 'info');
            }
        } catch (err) {
            console.warn('Verbindungssuche:', err);
            if (silent) return;
            if (page) {
                A.showToast(err.message || 'Laden fehlgeschlagen', 'warning');
            } else {
                list.innerHTML = `<div class="error-card glass-card routes-error">
                    <strong>Verbindungen konnten nicht geladen werden.</strong>
                    <span>${esc(err.message || '')}</span>
                    <button type="button" class="routes-retry">Nochmal versuchen</button>
                </div>`;
                const r = list.querySelector('.routes-retry');
                if (r) r.addEventListener('click', () => search());
                setMeta(`${shortName(from.name)} → ${shortName(destStation.name)}`, 'Fehler beim Laden');
            }
        } finally {
            if (seq === reqSeq || page) loading.hidden = true;
            if (moreBtn) { moreBtn.disabled = false; moreBtn.classList.remove('loading'); }
        }
    }

    function setMeta(title, meta) {
        const t = $('routesTitle'), m = $('routesMeta');
        if (t) t.textContent = title;
        if (m) m.textContent = meta;
    }

    function scheduleRefresh() {
        clearInterval(refreshTimer);
        refreshTimer = setInterval(() => {
            const view = $('planRoutes');
            if (!view || view.hidden || document.hidden || !state.params || !A.isNowMode()) return;
            if (Date.now() - lastLoadedAt < REFRESH_MS - 2000) return;
            search({ silent: true });
        }, 15000);
    }

    // ------------------------------------------------------------------
    // Rendering
    // ------------------------------------------------------------------
    function render() {
        const list = $('routesList'), empty = $('routesEmpty');
        const from = A.getCurrentStation();
        const conns = state.conns || [];
        const fromN = shortName((state.from && state.from.name) || from.name);
        const toN = shortName((state.to && state.to.name) || (destStation && destStation.name));
        const when = new Date().toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
        const viaTxt = (state.via || []).length ? `über ${(state.via || []).map(v => shortName(v.name)).join(', ')} · ` : '';
        setMeta(`${fromN} → ${toN}`, `${viaTxt}${conns.length} ${conns.length === 1 ? 'Verbindung' : 'Verbindungen'} · ${timeMode === 'arr' ? 'Ankunft' : 'Abfahrt'} · Echtzeit von ${when}`);

        const notice = $('routesNotice');
        if (notice) {
            notice.hidden = !state.notice;
            notice.textContent = state.notice || '';
        }

        list.innerHTML = '';
        if (!conns.length) {
            empty.hidden = false;
            const et = empty.querySelector('.empty-title'), es = empty.querySelector('.empty-subtitle');
            if (state.viaNone && state.viaNone.length) {
                const stays = (state.via || []).some(v => v.stay);
                if (et) et.textContent = `Keine Verbindung über ${state.viaNone.map(shortName).join(' und ')}`;
                if (es) es.textContent = `Keine Fahrt kommt ${state.viaNone.length > 1 ? 'in dieser Reihenfolge ' : ''}dort vorbei${stays ? ' – oder es bleibt nicht genug Zeit für den Aufenthalt' : ''}. Probier eine andere Uhrzeit${stays ? ', einen kürzeren Aufenthalt' : ''} oder entferne einen Zwischenhalt.`;
            } else {
                if (et) et.textContent = 'Keine Verbindung gefunden';
                if (es) es.textContent = 'Probier eine andere Uhrzeit, mehr Verkehrsmittel oder mehr Umstiege in den Optionen.';
            }
        } else {
            empty.hidden = true;
        }
        const fastest = conns.length > 1 ? conns.reduce((a, b) => (b.durationMin < a.durationMin ? b : a)) : null;
        conns.forEach((c, i) => list.appendChild(card(c, i, c === fastest)));

        $('routesEarlier').hidden = !state.earlier;
        $('routesLater').hidden = !state.later;
    }

    function card(c, idx, isFastest, ctx) {
        ctx = ctx || {};
        const el = document.createElement('article');
        el.className = 'route-card' + (c.cancelled ? ' is-cancelled' : '') + (c.broken ? ' is-broken' : '');
        el.dataset.key = c.key || '';
        el.setAttribute('role', 'listitem');
        el.style.setProperty('--i', idx);
        const open = expanded.has(c.key);
        if (open) el.classList.add('open');

        const transit = c.legs.filter(l => l.kind === 'transit');
        const badges = [];
        if (c.cancelled) badges.push('<span class="route-chip bad">Fällt aus</span>');
        else if (c.broken) badges.push('<span class="route-chip bad">Anschluss nicht erreichbar</span>');
        else if (c.risky) badges.push('<span class="route-chip warn">Anschluss knapp</span>');
        const delayed = transit.filter(l => (l.from.delay || 0) >= 3);
        if (delayed.length && !c.cancelled) badges.push(`<span class="route-chip warn">${esc(delayed[0].label)} +${delayed[0].from.delay}</span>`);
        if (isFastest && !c.cancelled) badges.push('<span class="route-chip good">Schnellste</span>');
        if (c.price) badges.push(`<span class="route-chip price" title="${esc(priceTitle(c))}"><svg class="ico" aria-hidden="true"><use href="#i-ticket"/></svg>${esc(fmtPrice(c.price))}</span>`);
        if (c.dticket) badges.push('<span class="route-chip good" title="Mit dem Deutschlandticket nutzbar">D-Ticket</span>');
        if (!ctx.saved && isSaved(c)) badges.push('<span class="route-chip saved" title="Gespeichert"><svg class="ico" aria-hidden="true"><use href="#i-bookmark"/></svg>Gespeichert</span>');

        const mins = A.isNowMode() ? minutesUntil(c.dep && c.dep.iso) : null;
        const countdown = mins != null && mins >= 0 && mins <= 90
            ? `<span class="route-countdown${mins <= 5 ? ' soon' : ''}">${mins === 0 ? 'jetzt' : `in ${mins} Min`}</span>` : '';

        el.innerHTML = `
            <button type="button" class="route-summary" aria-expanded="${open}">
                <span class="route-times">${timeHtml(c.dep, true)}<span class="route-arrow" aria-hidden="true">→</span>${timeHtml(c.arr, true)}</span>
                <span class="route-meta">${esc(fmtDur(c.durationMin))} · ${esc(fmtTransfers(c.transfers))}${countdown ? ' · ' + countdown : ''}</span>
                ${fromLine(c)}
                ${viaLine(c)}
                <span class="route-badges">${badges.join('')}</span>
                ${bar(c)}
                <span class="route-toggle-hint"><span>${open ? 'Weniger' : 'Details'}</span><span class="chev" aria-hidden="true">▾</span></span>
            </button>
            <div class="route-details"${open ? '' : ' hidden'}>${details(c, ctx)}</div>
        `;
        el.querySelector('.route-summary').addEventListener('click', () => {
            const isOpen = !el.classList.contains('open');
            el.classList.toggle('open', isOpen);
            el.querySelector('.route-details').hidden = !isOpen;
            el.querySelector('.route-summary').setAttribute('aria-expanded', String(isOpen));
            el.querySelector('.route-toggle-hint span').textContent = isOpen ? 'Weniger' : 'Details';
            if (isOpen) expanded.add(c.key); else expanded.delete(c.key);
        });
        wireDetails(el, c, ctx);
        if (window.MVBFormation) {
            el.querySelectorAll('.fm-leg').forEach((slot) => {
                try { window.MVBFormation.mountLeg(slot, c.legs[Number(slot.dataset.leg)]); } catch (e) { slot.remove(); }
            });
        }
        return el;
    }

    function fromLine(c) {
        const first = (c.legs || []).find(l => l.kind === 'transit');
        if (!first) return '';
        const walk = c.legs[0] && c.legs[0].kind === 'walk' ? c.legs[0] : null;
        const plat = first.from.rtPlatform || first.from.platform;
        const platTxt = plat ? ` · ${/^[A-Za-z]$/.test(plat) ? 'Steig' : 'Gl.'} ${esc(plat)}` : '';
        return `<span class="route-from">${walk ? `<span class="rf-walk">🚶 ${esc(walk.durationMin)} Min zu</span> ` : ''}${lineBadge(first, true)} ab <strong>${esc(shortName(first.from.name))}</strong>${platTxt}</span>`;
    }

    const stayTxt = (m) => m >= 60 ? `${Math.floor(m / 60)} Std${m % 60 ? ' ' + (m % 60) + ' Min' : ''}` : `${m} Min`;
    function viaLine(c) {
        if (!(c.via || []).length) return '';
        const items = c.via.map(v => {
            const when = v.through ? (v.arr || v.dep || '') : (v.arr && v.dep && v.arr !== v.dep ? `${v.arr}–${v.dep}` : (v.arr || v.dep || ''));
            const extra = !v.through && v.stayMin ? ` · ${stayTxt(v.stayMin)}` : '';
            return `<span class="rv-item"><svg class="ico" aria-hidden="true"><use href="#i-via"/></svg><b>${esc(shortName(v.name))}</b><span class="rv-time">${esc(when)}${esc(extra)}</span></span>`;
        });
        return `<span class="route-via" aria-label="über ${esc(c.via.map(v => shortName(v.name)).join(', '))}"><span class="rv-label">über</span>${items.join('<span class="rv-sep" aria-hidden="true">›</span>')}</span>`;
    }

    function viaTag(c, n) {
        const v = (c.via || [])[n - 1];
        if (!v) return '';
        const txt = v.through ? `Zwischenhalt ${n} · Durchfahrt` : `Zwischenhalt ${n}${v.stayMin ? ' · ' + stayTxt(v.stayMin) + ' Aufenthalt' : ''}`;
        return `<span class="tl-via-tag"><svg class="ico" aria-hidden="true"><use href="#i-via"/></svg>${esc(txt)}</span>`;
    }

    function bar(c) {
        const parts = [];
        c.legs.forEach(l => {
            if (l.kind === 'transit') {
                const dark = A.getLuminance(l.color) > 180;
                parts.push(`<span class="route-seg${dark ? ' dark-text' : ''}${l.cancelled ? ' cancelled' : ''}" style="flex:${Math.max(l.durationMin, 3)} 1 0;background:${esc(l.color)}" title="${esc(l.line)} · ${esc(fmtDur(l.durationMin))}">${esc(l.label || l.line)}</span>`);
            } else if (l.kind === 'transfer' && (l.walkMin || 0) > 0) {
                parts.push(`<span class="route-seg walk" style="flex:${Math.max(l.walkMin, 2)} 1 0" title="Umstieg ${l.walkMin} Min"></span>`);
            } else if (l.kind === 'walk') {
                parts.push(`<span class="route-seg walk" style="flex:${Math.max(l.durationMin, 2)} 1 0" title="Fußweg ${l.durationMin} Min"></span>`);
            }
        });
        return `<span class="route-bar" aria-hidden="true">${parts.join('')}</span>`;
    }

    function normName(n) {
        return shortName(n).toLowerCase().replace(/\s*\((tram|bus|tram\/bus)\)/g, '').replace(/[^a-z0-9äöüß]/g, '');
    }

    /* Timeline rows: [time | rail | content]. The rail draws the coloured ride segments and the dotted walks,
       a transfer at the very same stop merges arrival + departure into one node. */
    function details(c, ctx) {
        ctx = ctx || {};
        const items = c.legs || [];
        const rows = [];
        let prevSeg = null;        // what the rail above the next stop looks like
        let pending = null;        // arrival merged into the next departure (same-stop transfer)
        for (let i = 0; i < items.length; i++) {
            const it = items[i];
            if (it.kind === 'transit') {
                rows.push(stopRow({ name: it.from.name, dep: it.from, arr: pending && pending.pt, transfer: pending && pending.tr,
                    top: prevSeg, bottom: { color: it.color }, cancelled: it.cancelled, c }));
                rows.push(rideRow(it, i, c));
                pending = null;
                const tr = items[i + 1], nxt = items[i + 2];
                const sameStop = tr && tr.kind === 'transfer' && nxt && nxt.kind === 'transit' &&
                    normName(it.to.name) === normName(nxt.from.name);
                if (sameStop) {
                    pending = { pt: it.to, tr };
                    prevSeg = { color: it.color };
                    i += 1;            // the transfer is shown inside the merged stop
                    continue;
                }
                const after = items[i + 1];
                rows.push(stopRow({ name: it.to.name, arr: it.to, top: { color: it.color },
                    bottom: after ? { walk: true } : null, last: !after, c }));
                prevSeg = after ? { walk: true } : null;
            } else {
                rows.push(walkRow(it));
                prevSeg = { walk: true };
                if (i === 0) rows.unshift(stopRow({ name: it.from.name, dep: it.from, top: null, bottom: { walk: true }, start: true, c }));
                if (i === items.length - 1) rows.push(stopRow({ name: it.to.name, arr: it.to, top: { walk: true }, bottom: null, last: true, c }));
            }
        }
        const transit = items.filter(l => l.kind === 'transit');
        const out = [`<div class="tl">${rows.join('')}</div>`];
        out.push(`<div class="route-actions">
            <button type="button" class="route-action primary" data-act="follow"${transit.some(l => l.journeyId) ? '' : ' disabled'}><span class="live-dot" aria-hidden="true"></span>Fahrt verfolgen</button>
            <button type="button" class="route-action save${isSaved(c) ? ' on' : ''}" data-act="save" aria-pressed="${isSaved(c)}"><svg class="ico" aria-hidden="true"><use href="#i-bookmark"/></svg><span>${isSaved(c) ? 'Gespeichert' : 'Speichern'}</span></button>
            <button type="button" class="route-action" data-act="share"><svg class="ico" aria-hidden="true"><use href="#i-share"/></svg>Teilen</button>
            <button type="button" class="route-action" data-act="return"><svg class="ico" aria-hidden="true"><use href="#i-swap"/></svg>Rückfahrt</button>
        </div>`);
        if (c.price) out.push(priceBox(c));
        else if (c.dticket) out.push('<p class="route-foot">Preis je nach Tarifzone (marego) · mit dem <strong>Deutschlandticket</strong> ohne Aufpreis.</p>');
        if (c.source === 'nasa') out.push('<p class="route-foot">Quelle: NASA (Mitteldeutschland).</p>');
        return out.join('');
    }

    function railHtml(top, bottom, dotColor, opts) {
        opts = opts || {};
        const seg = (sg, pos) => !sg ? '' : sg.walk
            ? `<span class="tl-seg ${pos} walk"></span>`
            : `<span class="tl-seg ${pos}" style="--c:${esc(sg.color)}"></span>`;
        const dotStyle = opts.split
            ? `style="--c:${esc(opts.split[0])};--c2:${esc(opts.split[1])}"`
            : `style="--c:${esc(dotColor || 'var(--text-muted)')}"`;
        return `<div class="tl-rail">${seg(top, 'top')}${seg(bottom, 'bottom')}<span class="tl-dot${opts.split ? ' split' : ''}${opts.end ? ' end' : ''}" ${dotStyle}></span></div>`;
    }

    function stopRow(o) {
        const dotColor = (o.bottom && o.bottom.color) || (o.top && o.top.color) || null;
        const split = o.arr && o.dep && o.top && o.top.color && o.bottom && o.bottom.color && o.top.color !== o.bottom.color
            ? [o.top.color, o.bottom.color] : null;
        let time;
        if (o.arr && o.dep) {
            time = `<span class="tl-arr">an ${esc(o.arr.rt || o.arr.planned)}</span>${timeHtml(o.dep)}`;
        } else {
            time = timeHtml(o.dep || o.arr);
        }
        const pt = o.dep || o.arr;
        let transfer = '';
        if (o.transfer) {
            const t = o.transfer;
            const cls = t.broken ? 'bad' : (t.risky ? 'warn' : '');
            const txt = t.broken ? 'Anschluss wahrscheinlich weg' : (t.risky ? `Umsteigen · nur ${t.bufferMin} Min – knapp!` : `Umsteigen · ${t.bufferMin != null ? t.bufferMin + ' Min' : 'gleicher Halt'}`);
            transfer = `<span class="tl-transfer ${cls}"><svg class="ico" aria-hidden="true"><use href="#${cls ? 'i-alert' : 'i-swap'}"/></svg>${esc(txt)}</span>`;
        }
        const tag = o.last ? '<span class="tl-goal">Ziel</span>' : (o.start ? '<span class="tl-goal start">Start</span>' : '');
        const viaN = (o.dep && o.dep.via) || (o.arr && o.arr.via) || 0;
        const viaHtml = viaN && o.c ? viaTag(o.c, viaN) : '';
        return `<div class="tl-row tl-stop${o.cancelled ? ' cancelled' : ''}${viaN ? ' is-via' : ''}">
            <div class="tl-time">${time}</div>
            ${railHtml(o.top, o.bottom, dotColor, { split, end: o.last })}
            <div class="tl-body"><div class="tl-stopline"><strong>${esc(o.name)}</strong>${platformTag(pt)}${delayTag(pt)}${tag}</div>${viaHtml}${transfer}</div>
        </div>`;
    }

    function rideRow(l, i, c) {
        const stops = l.stops || [];
        const viaStops = stops.filter(st => st.via);
        const viaPass = viaStops.length ? `<div class="tl-via-pass">${viaStops.map(st =>
            `<span><svg class="ico" aria-hidden="true"><use href="#i-via"/></svg>fährt über <b>${esc(st.name)}</b>${st.planned ? ` · ${esc(st.rt || st.planned)}` : ''}<em>Zwischenhalt ${st.via}</em></span>`).join('')}</div>` : '';
        const notes = l.notes || [];
        const attrs = (l.attrs || []).length ? `<span class="tl-attrs">${(l.attrs || []).map(esc).join(' · ')}</span>` : '';
        const noteHtml = notes.length ? `<div class="tl-notes"><p>${esc(notes[0])}</p>${notes.length > 1 || notes[0].length > 90 ? '<button type="button" class="tl-more">mehr</button>' : ''}${notes.slice(1).map(n => `<p class="extra">${esc(n)}</p>`).join('')}</div>` : '';
        return `<div class="tl-row tl-ride${l.cancelled ? ' cancelled' : ''}">
            <div class="tl-time"><span class="tl-dur">${esc(fmtDur(l.durationMin))}</span></div>
            <div class="tl-rail"><span class="tl-seg full" style="--c:${esc(l.color)}"></span></div>
            <div class="tl-body">
                <div class="tl-line">${lineBadge(l)}<span class="tl-dir">${esc(l.direction || '')}</span></div>
                <span class="tl-sub">${esc(l.type === 'bus' && l.mvb === false ? 'Regionalbus' : (TYPE_NAMES[l.type] || ''))}${l.operator ? ' · ' + esc(l.operator) : ''}</span>
                ${viaPass}
                ${stops.length ? `<button type="button" class="tl-stops-toggle" aria-expanded="false">${stops.length} Zwischenhalt${stops.length > 1 ? 'e' : ''}<span aria-hidden="true">▾</span></button>
                <ol class="tl-stops" hidden>${stops.map(st => `<li class="${st.cancelled ? 'cancelled' : ''}${st.via ? ' is-via' : ''}"><span class="ls-time">${esc(st.rt || st.planned || '')}</span><span class="ls-name">${esc(st.name)}</span>${st.delay > 0 ? `<span class="ls-delay">+${st.delay}</span>` : ''}</li>`).join('')}</ol>` : ''}
                ${noteHtml}
                ${attrs}
                ${l.trainCat && l.trainNum && l.fromEva ? `<div class="fm-leg" data-leg="${i}"></div>` : ''}
                ${l.journeyId ? `<button type="button" class="tl-line-btn" data-leg="${i}"><svg class="ico" aria-hidden="true"><use href="#i-route"/></svg>Ganzer Linienverlauf</button>` : ''}
            </div>
        </div>`;
    }

    function walkRow(w) {
        const isTransfer = w.kind === 'transfer';
        const mins = isTransfer ? w.walkMin : w.durationMin;
        const cls = isTransfer ? (w.broken ? ' bad' : (w.risky ? ' warn' : '')) : '';
        let text;
        if (isTransfer) {
            text = w.inStation ? `Umsteigen im Bahnhof${mins ? ' · ' + mins + ' Min Fußweg' : ''}` : `Fußweg${w.distance ? ' ' + w.distance + ' m' : ''}${mins ? ' · ' + mins + ' Min' : ''}`;
            if (!w.inStation && w.at) text += ` zu ${shortName(w.at)}`;
        } else {
            text = `Fußweg${w.distance ? ' ' + w.distance + ' m' : ''} · ${w.durationMin} Min`;
        }
        let buffer = '';
        if (isTransfer && w.bufferMin != null) {
            buffer = w.broken ? 'Anschluss wahrscheinlich weg' : (w.risky ? `nur ${w.bufferMin} Min Puffer – knapp!` : `${w.bufferMin} Min Puffer`);
        }
        return `<div class="tl-row tl-walk${cls}">
            <div class="tl-time"><span class="tl-dur">${mins ? esc(mins + ' Min') : ''}</span></div>
            <div class="tl-rail"><span class="tl-seg full walk"></span><span class="tl-walk-icon"><svg class="ico" aria-hidden="true"><use href="#${cls ? 'i-alert' : 'i-walk'}"/></svg></span></div>
            <div class="tl-body"><span class="tl-walktext">${esc(text)}</span>${buffer ? `<span class="tl-buffer">${esc(buffer)}</span>` : ''}</div>
        </div>`;
    }

    function wireDetails(el, c, ctx) {
        ctx = ctx || {};
        el.querySelectorAll('.tl-stops-toggle').forEach(b => {
            b.addEventListener('click', () => {
                const ol = b.nextElementSibling;
                const openNow = ol.hidden;
                ol.hidden = !openNow;
                b.setAttribute('aria-expanded', String(openNow));
                b.classList.toggle('open', openNow);
            });
        });
        el.querySelectorAll('.tl-more').forEach(b => {
            b.addEventListener('click', () => {
                const box = b.closest('.tl-notes');
                const open = !box.classList.contains('open');
                box.classList.toggle('open', open);
                b.textContent = open ? 'weniger' : 'mehr';
            });
        });
        el.querySelectorAll('.tl-line-btn').forEach(b => {
            b.addEventListener('click', () => follow(c, parseInt(b.dataset.leg, 10)));
        });
        el.querySelectorAll('.route-action').forEach(b => {
            b.addEventListener('click', () => {
                const act = b.dataset.act;
                if (act === 'follow') follow(c, null, ctx);
                else if (act === 'share') share(c, ctx);
                else if (act === 'return') { if (ctx.saved) loadSaved(ctx.saved, true); else reverse(); }
                else if (act === 'save') toggleSave(c, ctx, b);
            });
        });
    }

    // ------------------------------------------------------------------
    // Actions
    // ------------------------------------------------------------------
    function dayOffsetOf(iso) {
        if (!iso) return 0;
        const d = new Date(iso.slice(0, 10) + 'T00:00:00');
        const t = new Date(); t.setHours(0, 0, 0, 0);
        return isNaN(d) ? 0 : Math.round((d - t) / 86400000);
    }

    function legDeps(c) {
        const transit = c.legs.map((l, i) => ({ l, i })).filter(x => x.l.kind === 'transit' && x.l.journeyId);
        const deps = transit.map(({ l, i }) => ({
            journey_id: l.journeyId,
            card_journey_id: `route-${c.key}-${i}`,
            line: l.line, label: l.label, direction: l.direction,
            time: l.from.planned, delay: l.from.delay || 0, lineColor: l.color, type: l.type,
            operator: l.operator, station_name: l.from.name, boardStop: l.from.name, alightStop: l.to.name,
            date: (l.from.plannedIso || '').slice(0, 10), matchMvb: (l.src === 'db' || l.src === 'tr') && !!l.mvb,
            _legIndex: i,
            trainCat: l.trainCat, trainNum: l.trainNum, fromEva: l.fromEva, occupancy: l.occupancy,
            day_offset: dayOffsetOf(l.from.plannedIso),
        }));
        deps.forEach((d, k) => { d.tripLegs = deps; d.tripLegIndex = k; d.tripConn = c; });
        return deps;
    }

    function follow(c, legIdx, ctx) {
        if (legIdx == null) {
            // whole journey: boarding → stops → walk → next vehicle …
            if (ctx && ctx.saved) closeSaved();
            A.openTripView(c, tripContext(c, ctx));
            return;
        }
        const deps = legDeps(c);
        const pick = deps.find(d => d._legIndex === legIdx);
        if (!pick) {
            A.showToast('Für diese Linie gibt es keinen Linienverlauf', 'info');
            return;
        }
        A.handleItemSelection(pick);
    }

    function endNames(ctx) {
        if (ctx && ctx.saved) return { from: ctx.saved.search.from.name, to: ctx.saved.search.to.name };
        return {
            from: (state.from && state.from.name) || A.getCurrentStation().name,
            to: (state.to && state.to.name) || (destStation && destStation.name),
        };
    }

    function tripContext(c, ctx) {
        const { from, to } = endNames(ctx);
        return {
            key: c.key, from: shortName(from), to: shortName(to),
            legDeps: legDeps(c),
            getFresh: () => state.conns.find(x => x.key === c.key) || (getSaved().find(e => e.id === c.key) || {}).conn || c,
        };
    }

    function share(c, ctx) {
        const { from, to } = endNames(ctx);
        const lines = c.legs.filter(l => l.kind === 'transit').map(l =>
            `${l.from.rt || l.from.planned} ${l.label} ab ${l.from.name}${l.from.platform ? ' (' + l.from.platform + ')' : ''} → ${l.to.name} an ${l.to.rt || l.to.planned}`);
        const viaTxt = (c.via || []).length ? ` (über ${c.via.map(v => shortName(v.name)).join(', ')})` : '';
        const text = `🚋 ${shortName(from)} → ${shortName(to)}${viaTxt}\n${c.dep.rt || c.dep.planned} – ${c.arr.rt || c.arr.planned} · ${fmtDur(c.durationMin)} · ${fmtTransfers(c.transfers)}\n\n${lines.join('\n')}\n\nGefunden mit Magdeburg Mobil`;
        if (navigator.share) {
            navigator.share({ title: 'Meine Verbindung', text }).catch(() => {});
        } else if (navigator.clipboard) {
            navigator.clipboard.writeText(text).then(() => A.showToast('Verbindung kopiert 📋', 'success'),
                () => A.showToast('Kopieren nicht möglich', 'warning'));
        }
    }

    function reverse() {
        const from = A.getCurrentStation();
        const to = destStation;
        if (!to) return;
        A.setCurrentStation(to);
        setDest(from);
        if (vias.length > 1) { vias.reverse(); renderVias(); }
        A.announceToScreenReader('Rückfahrt wird gesucht.');
        search();
    }

    function swap() {
        const btn = $('swapBtn');
        if (btn) {
            btn.classList.remove('spin');
            void btn.offsetWidth;
            btn.classList.add('spin');
        }
        if (!hasDestination()) {
            A.showToast('Gib zuerst ein Ziel ein, dann kann ich tauschen 😉', 'info');
            const di = $('destInput');
            if (di) di.focus();
            return;
        }
        const from = A.getCurrentStation();
        const di = $('destInput');
        const to = destStation || { id: di.value.trim(), name: di.value.trim() };
        A.setCurrentStation(to);
        setDest(from);
        if (vias.length > 1) { vias.reverse(); renderVias(); }
        A.announceToScreenReader('Start und Ziel getauscht.');
        const view = $('planRoutes');
        if (view && !view.hidden && state.params) search();
    }

    // ------------------------------------------------------------------
    // Gemerkte Suchen (Strecke + Zwischenhalte + Optionen) und Suchverlauf
    // ------------------------------------------------------------------
    let applyingSearch = false;
    const searchId = (s) => [s.from.name, ...(s.via || []).map(v => `${v.name}@${v.stay || 0}`), s.to.name].join('→');

    function getSavedSearches() {
        try {
            const l = JSON.parse(localStorage.getItem(SEARCH_KEY) || '[]');
            return Array.isArray(l) ? l.filter(e => e && e.from && e.to && e.from.name && e.to.name) : [];
        } catch (e) { return []; }
    }

    function putSavedSearches(list) {
        try { localStorage.setItem(SEARCH_KEY, JSON.stringify(list.slice(0, SEARCH_MAX))); }
        catch (e) { A.showToast('Speicher voll – lösch ein paar gemerkte Suchen', 'warning'); return false; }
        updateSavedBadge();
        renderRecent();
        updateSaveSearchBtn();
        return true;
    }

    function optionsSnapshot() {
        const st = window.MVBSettings ? window.MVBSettings.get() : null;
        return st ? { modes: st.modes, maxChanges: st.maxChanges, minChange: st.minChange, dticket: !!st.dticket, bike: !!st.bike } : null;
    }

    function optionsText(o) {
        if (!o) return '';
        const out = [];
        if (o.dticket) out.push('nur D-Ticket');
        if (o.maxChanges >= 0) out.push(o.maxChanges === 0 ? 'ohne Umstieg' : `max. ${o.maxChanges} Umstieg${o.maxChanges > 1 ? 'e' : ''}`);
        if (o.minChange > 0) out.push(`${o.minChange} Min Umstiegszeit`);
        if (o.bike) out.push('Fahrrad');
        const modes = o.modes ? Object.keys(o.modes) : [];
        const off = modes.filter(k => !o.modes[k]);
        if (off.length) out.push(`ohne ${off.map(k => TYPE_NAMES[k] || k).join(', ')}`);
        return out.join(' · ');
    }

    function isSearchSaved(sn) { return !!sn && getSavedSearches().some(e => e.id === searchId(sn)); }

    function toggleSaveSearch(sn) {
        sn = sn || state.search;
        if (!sn) return;
        const list = getSavedSearches();
        const id = searchId(sn);
        const idx = list.findIndex(e => e.id === id);
        if (idx >= 0) {
            list.splice(idx, 1);
            putSavedSearches(list);
            A.showToast('Suche nicht mehr gemerkt', 'info');
        } else {
            list.unshift({ id, savedAt: Date.now(), from: sn.from, to: sn.to, via: sn.via || [], opts: sn.opts || optionsSnapshot() });
            if (!putSavedSearches(list)) return;
            const vs = (sn.via || []).length ? ` über ${sn.via.map(v => shortName(v.name)).join(', ')}` : '';
            A.showToast('Suche gemerkt', 'success', { sub: `${shortName(sn.from.name)} → ${shortName(sn.to.name)}${vs} – mit einem Tipp wieder da` });
        }
        if (savedOverlay && !savedOverlay.hidden) renderSaved();
    }

    function updateSaveSearchBtn() {
        const b = $('routesSaveSearch');
        if (!b) return;
        b.hidden = !state.search;
        const on = isSearchSaved(state.search);
        b.classList.toggle('on', on);
        b.setAttribute('aria-pressed', String(on));
        b.querySelector('span').textContent = on ? 'Gemerkt' : 'Suche merken';
        b.title = on ? 'Gemerkte Suche entfernen' : 'Diese Suche (mit Zwischenhalten) merken';
    }

    function renderSearchChips(anchor) {
        let wrap = $('savedSearchChips');
        if (!wrap && anchor) {
            wrap = document.createElement('div');
            wrap.id = 'savedSearchChips';
            wrap.className = 'quick-stations quick-routes saved-search-chips only-routes';
            wrap.setAttribute('aria-label', 'Gemerkte Suchen');
            anchor.parentNode.insertBefore(wrap, anchor.nextSibling);
        }
        if (!wrap) return;
        const list = getSavedSearches();
        wrap.hidden = list.length === 0;
        wrap.innerHTML = list.length ? '<span class="quick-stations-label"><svg class="ico" aria-hidden="true"><use href="#i-star"/></svg>Gemerkt</span>' : '';
        list.forEach(e => {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'quick-station-chip route-chip saved-search-chip';
            const vs = (e.via || []).length ? ` · über ${e.via.map(v => shortName(v.name)).join(', ')}` : '';
            b.textContent = `${shortName(e.from.name)} → ${shortName(e.to.name)}${vs}`;
            b.title = `${e.from.name} → ${e.to.name}${vs}${optionsText(e.opts) ? ' · ' + optionsText(e.opts) : ''}`;
            b.addEventListener('click', () => applySearch(e, false));
            wrap.appendChild(b);
        });
    }

    /* Put a saved/recent search back into the form and search (now). */
    function applySearch(e, reversed) {
        const from = reversed ? e.to : e.from, to = reversed ? e.from : e.to;
        applyingSearch = true;
        try {
            if (e.opts && window.MVBSettings) {
                const cur = optionsSnapshot();
                if (JSON.stringify(cur) !== JSON.stringify(e.opts)) {
                    window.MVBSettings.set(JSON.parse(JSON.stringify(e.opts)));
                    A.showToast('Optionen der gemerkten Suche übernommen', 'info', { sub: optionsText(e.opts) || 'Standard-Optionen' });
                }
            }
        } finally { applyingSearch = false; }
        A.setCurrentStation(from);
        setDest(to);
        const vs = (e.via || []).map(v => ({ station: { id: v.id, name: v.name, kind: v.kind }, text: v.name, stay: v.stay || 0 }));
        setVias(reversed ? vs.reverse() : vs);
        const nowBtn = $('nowBtn');
        if (nowBtn && !A.isNowMode()) nowBtn.click();
        setTimeMode('dep');
        closeSaved();
        A.switchTab('departures');
        A.setPlanView('routes');
        search();
    }

    // ------------------------------------------------------------------
    // Gespeicherte Verbindungen (lokal, mit Zwischenhalten)
    // ------------------------------------------------------------------
    let savedOverlay = null;
    let savedLastFocus = null;
    let savedTab = null;
    const refreshing = new Set();

    const isoMs = (iso) => { const d = iso ? new Date(iso) : null; return d && !isNaN(d) ? d.getTime() : 0; };
    const arrMs = (c) => isoMs((c.arr && (c.arr.iso || c.arr.plannedIso)) || '');
    const depMs = (c) => isoMs((c.dep && (c.dep.iso || c.dep.plannedIso)) || '');

    function getSaved() {
        try {
            const l = JSON.parse(localStorage.getItem(SAVED_KEY) || '[]');
            const limit = Date.now() - 14 * 86400000;                    // past trips stay two weeks
            return Array.isArray(l) ? l.filter(e => e && e.id && e.conn && e.search && (arrMs(e.conn) || e.savedAt) > limit) : [];
        } catch (e) { return []; }
    }

    function putSaved(list) {
        try { localStorage.setItem(SAVED_KEY, JSON.stringify(list.slice(0, SAVED_MAX))); }
        catch (e) { A.showToast('Speicher voll – lösch ein paar alte Verbindungen', 'warning'); return false; }
        updateSavedBadge();
        return true;
    }

    function isSaved(c) { return !!(c && c.key) && getSaved().some(e => e.id === c.key); }

    function toggleSave(c, ctx, btn) {
        const list = getSaved();
        const idx = list.findIndex(e => e.id === c.key);
        if (idx >= 0) {
            list.splice(idx, 1);
            putSaved(list);
            A.showToast('Gespeicherte Verbindung entfernt', 'info');
        } else {
            const search = (ctx && ctx.saved && ctx.saved.search) || state.search;
            if (!search) return;
            list.unshift({ id: c.key, savedAt: Date.now(), updatedAt: Date.now(), conn: JSON.parse(JSON.stringify(c)), search });
            if (!putSaved(list)) return;
            const vs = (search.via || []).length ? ` · über ${search.via.map(v => shortName(v.name)).join(', ')}` : '';
            A.showToast('Verbindung gespeichert', 'success', { sub: `${shortName(search.from.name)} → ${shortName(search.to.name)}${vs} – findest du unter „Gespeichert“` });
        }
        const on = isSaved(c);
        document.querySelectorAll('.route-card').forEach(el => {
            if (el.dataset.key !== c.key) return;
            el.querySelectorAll('.route-action.save').forEach(x => {
                x.classList.toggle('on', on);
                x.setAttribute('aria-pressed', String(on));
                x.querySelector('span').textContent = on ? 'Gespeichert' : 'Speichern';
                x.classList.remove('pop'); void x.offsetWidth; if (on) x.classList.add('pop');
            });
            if (!el.closest('.saved-sheet')) {
                const badges = el.querySelector('.route-badges');
                const chip = badges && badges.querySelector('.route-chip.saved');
                if (on && badges && !chip) badges.insertAdjacentHTML('beforeend', '<span class="route-chip saved" title="Gespeichert"><svg class="ico" aria-hidden="true"><use href="#i-bookmark"/></svg>Gespeichert</span>');
                if (!on && chip) chip.remove();
            }
        });
        if (savedOverlay && !savedOverlay.hidden) renderSaved();
    }

    function updateSavedBadge() {
        const n = getSaved().filter(e => arrMs(e.conn) > Date.now()).length + getSavedSearches().length;
        const b = $('savedConnsCount');
        if (b) { b.hidden = n === 0; b.textContent = String(n); }
    }

    function dayLabel(iso) {
        const off = dayOffsetOf(iso);
        const d = new Date((iso || '').slice(0, 10) + 'T12:00:00');
        const date = isNaN(d) ? '' : d.toLocaleDateString('de-DE', { weekday: 'short', day: '2-digit', month: '2-digit' });
        if (off === 0) return { main: 'Heute', date };
        if (off === 1) return { main: 'Morgen', date };
        if (off === -1) return { main: 'Gestern', date };
        return { main: date, date: '' };
    }

    function buildSaved() {
        savedOverlay = document.createElement('div');
        savedOverlay.className = 'settings-overlay saved-overlay';
        savedOverlay.hidden = true;
        savedOverlay.innerHTML = `
            <div class="settings-sheet saved-sheet" role="dialog" aria-modal="true" aria-labelledby="savedTitle" tabindex="-1">
                <div class="settings-handle" aria-hidden="true"></div>
                <div class="settings-head">
                    <h2 id="savedTitle"><svg class="ico" aria-hidden="true"><use href="#i-bookmark"/></svg>Gespeicherte Verbindungen</h2>
                    <button type="button" class="settings-done" data-sclose>Fertig</button>
                </div>
                <div class="saved-tabs" role="tablist" aria-label="Was möchtest du sehen?">
                    <button type="button" class="saved-tab" role="tab" data-tab="trips"><svg class="ico" aria-hidden="true"><use href="#i-bookmark"/></svg>Fahrten<span class="saved-tab-n"></span></button>
                    <button type="button" class="saved-tab" role="tab" data-tab="searches"><svg class="ico" aria-hidden="true"><use href="#i-star"/></svg>Suchen<span class="saved-tab-n"></span></button>
                    <button type="button" class="saved-tab" role="tab" data-tab="history"><svg class="ico" aria-hidden="true"><use href="#i-history"/></svg>Verlauf<span class="saved-tab-n"></span></button>
                </div>
                <div class="settings-body saved-body"></div>
            </div>`;
        (document.getElementById('app') || document.body).appendChild(savedOverlay);
        savedOverlay.addEventListener('click', (e) => {
            if (e.target === savedOverlay || e.target.closest('[data-sclose]')) { closeSaved(); return; }
            const tab = e.target.closest('.saved-tab');
            if (tab) { savedTab = tab.dataset.tab; renderSaved(); return; }
            const q = e.target.closest('[data-qact]');
            if (q) { onSearchAction(q); return; }
            const t = e.target.closest('[data-sact]');
            if (!t) return;
            const entry = getSaved().find(x => x.id === t.closest('.saved-item').dataset.id);
            if (!entry) return;
            if (t.dataset.sact === 'remove') {
                putSaved(getSaved().filter(x => x.id !== entry.id));
                const item = t.closest('.saved-item');
                item.classList.add('leaving');
                setTimeout(renderSaved, 220);
                document.querySelectorAll(`#routesList .route-card`).forEach(el => {
                    if (el.dataset.key === entry.id) { const ch = el.querySelector('.route-chip.saved'); if (ch) ch.remove(); }
                });
            } else if (t.dataset.sact === 'search') {
                loadSaved(entry, false);
            } else if (t.dataset.sact === 'refresh') {
                refreshSaved(entry, true);
            }
        });
        savedOverlay.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); closeSaved(); } });
    }

    function openSaved(tab) {
        if (!savedOverlay) buildSaved();
        savedLastFocus = document.activeElement;
        const upcoming = getSaved().filter(e => arrMs(e.conn) > Date.now()).length;
        savedTab = tab || (upcoming ? 'trips' : (getSavedSearches().length ? 'searches' : (getSaved().length ? 'trips' : 'history')));
        renderSaved();
        savedOverlay.hidden = false;
        document.body.classList.add('settings-open');
        requestAnimationFrame(() => savedOverlay.classList.add('show'));
        const sheet = savedOverlay.querySelector('.saved-sheet');
        if (sheet) sheet.focus();
        // live state for the next trips (one after another, gently)
        const soon = getSaved().filter(e => { const d = depMs(e.conn); return d > Date.now() - 30 * 60000 && d < Date.now() + 24 * 3600000; });
        soon.slice(0, 5).reduce((p, e) => p.then(() => refreshSaved(e, false)), Promise.resolve());
    }

    function closeSaved() {
        if (!savedOverlay || savedOverlay.hidden) return;
        savedOverlay.classList.remove('show');
        document.body.classList.remove('settings-open');
        setTimeout(() => { savedOverlay.hidden = true; }, 180);
        if (savedLastFocus && savedLastFocus.focus) savedLastFocus.focus();
    }

    function renderSaved() {
        if (!savedOverlay) return;
        const counts = { trips: getSaved().length, searches: getSavedSearches().length, history: getRecent().length };
        savedOverlay.querySelectorAll('.saved-tab').forEach(t => {
            const on = t.dataset.tab === savedTab;
            t.classList.toggle('active', on);
            t.setAttribute('aria-selected', String(on));
            const n = counts[t.dataset.tab];
            t.querySelector('.saved-tab-n').textContent = n ? String(n) : '';
        });
        if (savedTab === 'searches' || savedTab === 'history') { renderSearchList(savedTab); return; }
        const body = savedOverlay.querySelector('.saved-body');
        const list = getSaved();
        const now = Date.now();
        const upcoming = list.filter(e => arrMs(e.conn) > now).sort((a, b) => depMs(a.conn) - depMs(b.conn));
        const past = list.filter(e => arrMs(e.conn) <= now).sort((a, b) => depMs(b.conn) - depMs(a.conn));
        body.innerHTML = '';
        if (!list.length) {
            body.innerHTML = `<div class="saved-empty">
                <span class="saved-empty-ico" aria-hidden="true"><svg class="ico"><use href="#i-bookmark"/></svg></span>
                <strong>Noch nichts gespeichert</strong>
                <span>Öffne eine Verbindung und tippe auf <b>„Speichern“</b>. Zwischenhalte und Aufenthalte werden mitgespeichert – und hier bekommst du die Fahrt später mit Live-Daten zurück.</span>
            </div>`;
            return;
        }
        const group = (title, items, isPast) => {
            if (!items.length) return;
            const h = document.createElement('h3');
            h.className = 'set-heading saved-group';
            h.textContent = `${title} · ${items.length}`;
            body.appendChild(h);
            items.forEach(e => body.appendChild(savedItem(e, isPast)));
        };
        group('Demnächst', upcoming, false);
        group('Vergangen', past, true);
    }

    function savedItem(e, isPast) {
        const s = e.search;
        const dl = dayLabel(e.conn.dep && e.conn.dep.plannedIso);
        const vias = (s.via || []).length ? `<span class="saved-via"><svg class="ico" aria-hidden="true"><use href="#i-via"/></svg>über ${esc(s.via.map(v => shortName(v.name) + (v.stay ? ` (${stayTxt(v.stay)})` : '')).join(', '))}</span>` : '';
        const upd = e.updatedAt ? new Date(e.updatedAt).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' }) : '';
        const wrap = document.createElement('section');
        wrap.className = 'saved-item' + (isPast ? ' past' : '') + (refreshing.has(e.id) ? ' refreshing' : '') + (e.missing ? ' missing' : '');
        wrap.dataset.id = e.id;
        wrap.innerHTML = `
            <header class="saved-head">
                <div class="saved-title">
                    <span class="saved-when"><b>${esc(dl.main)}</b>${dl.date ? ` · ${esc(dl.date)}` : ''}${isPast ? ' · vorbei' : ''}</span>
                    <span class="saved-route">${esc(shortName(s.from.name))} <span aria-hidden="true">→</span> ${esc(shortName(s.to.name))}</span>
                    ${vias}
                </div>
                <div class="saved-tools">
                    ${isPast ? '' : `<button type="button" class="via-tool saved-refresh" data-sact="refresh" title="Live-Stand holen" aria-label="Live-Stand holen"><svg class="ico" aria-hidden="true"><use href="#i-refresh"/></svg></button>`}
                    <button type="button" class="via-tool" data-sact="remove" title="Entfernen" aria-label="Gespeicherte Verbindung entfernen"><svg class="ico" aria-hidden="true"><use href="#i-trash"/></svg></button>
                </div>
            </header>`;
        const cardEl = card(e.conn, 0, false, { saved: e });
        wrap.appendChild(cardEl);
        const foot = document.createElement('div');
        foot.className = 'saved-foot';
        foot.innerHTML = `<span>${e.missing ? '<b class="warn">Nicht mehr im Fahrplan gefunden</b> · ' : ''}${isPast ? 'Gespeichert' : (upd ? `Live-Stand ${esc(upd)}` : '')}</span>
            <button type="button" class="saved-search" data-sact="search"><svg class="ico" aria-hidden="true"><use href="#i-search"/></svg>${isPast ? 'Strecke jetzt suchen' : 'In der Suche öffnen'}</button>`;
        wrap.appendChild(foot);
        return wrap;
    }

    function renderSearchList(kind) {
        const body = savedOverlay.querySelector('.saved-body');
        const list = kind === 'searches' ? getSavedSearches() : getRecent();
        body.innerHTML = '';
        if (!list.length) {
            body.innerHTML = kind === 'searches'
                ? `<div class="saved-empty"><span class="saved-empty-ico" aria-hidden="true"><svg class="ico"><use href="#i-star"/></svg></span>
                    <strong>Noch keine Suche gemerkt</strong>
                    <span>Such eine Verbindung und tippe über den Ergebnissen auf <b>„☆ Suche merken“</b> – Start, Ziel, Zwischenhalte mit Aufenthalt und deine Optionen werden gespeichert. Oder merk dir eine Suche aus dem Verlauf.</span></div>`
                : `<div class="saved-empty"><span class="saved-empty-ico" aria-hidden="true"><svg class="ico"><use href="#i-history"/></svg></span>
                    <strong>Noch kein Verlauf</strong><span>Deine letzten Verbindungssuchen erscheinen hier automatisch.</span></div>`;
            return;
        }
        if (kind === 'history') {
            const h = document.createElement('div');
            h.className = 'saved-hist-head';
            h.innerHTML = `<span>${list.length === 1 ? 'Deine letzte Suche' : `Deine letzten ${list.length} Suchen`}</span><button type="button" class="saved-clear" data-qact="clear">Verlauf löschen</button>`;
            body.appendChild(h);
        }
        list.forEach((e, i) => {
            const id = searchId(e);
            const saved = kind === 'searches' || isSearchSaved(e);
            const vs = (e.via || []).length ? `<span class="saved-via"><svg class="ico" aria-hidden="true"><use href="#i-via"/></svg>über ${esc(e.via.map(v => shortName(v.name) + (v.stay ? ` (${stayTxt(v.stay)})` : '')).join(', '))}</span>` : '';
            const opt = kind === 'searches' && optionsText(e.opts) ? `<span class="saved-opts"><svg class="ico" aria-hidden="true"><use href="#i-sliders"/></svg>${esc(optionsText(e.opts))}</span>` : '';
            const when = kind === 'history' && e.at ? new Date(e.at).toLocaleString('de-DE', { weekday: 'short', hour: '2-digit', minute: '2-digit' }) : '';
            const row = document.createElement('div');
            row.className = 'saved-search-row' + (kind === 'searches' ? ' is-saved' : '');
            row.dataset.idx = String(i);
            row.dataset.kind = kind;
            row.innerHTML = `
                <button type="button" class="ssr-main" data-qact="go" title="Jetzt suchen">
                    <span class="ssr-ico" aria-hidden="true"><svg class="ico"><use href="#${kind === 'searches' ? 'i-star' : 'i-history'}"/></svg></span>
                    <span class="ssr-text">
                        <span class="saved-route">${esc(shortName(e.from.name))} <span aria-hidden="true">→</span> ${esc(shortName(e.to.name))}</span>
                        ${vs}${opt}${when ? `<span class="ssr-when">${esc(when)}</span>` : ''}
                    </span>
                    <svg class="ico ssr-go" aria-hidden="true"><use href="#i-arrow-right"/></svg>
                </button>
                <div class="ssr-tools">
                    <button type="button" class="via-tool" data-qact="back" title="Rückweg suchen" aria-label="Rückweg suchen"><svg class="ico" aria-hidden="true"><use href="#i-swap"/></svg></button>
                    <button type="button" class="via-tool ssr-star${saved ? ' on' : ''}" data-qact="star" title="${saved ? 'Nicht mehr merken' : 'Suche merken'}" aria-label="${saved ? 'Nicht mehr merken' : 'Suche merken'}" aria-pressed="${saved}"><svg class="ico" aria-hidden="true"><use href="#i-star"/></svg></button>
                </div>`;
            row.dataset.id = id;
            body.appendChild(row);
        });
    }

    function onSearchAction(btn) {
        if (btn.dataset.qact === 'clear') {
            try { localStorage.removeItem(RECENT_KEY); } catch (e) { /* ignore */ }
            renderRecent();
            renderSaved();
            A.showToast('Verlauf gelöscht', 'info');
            return;
        }
        const row = btn.closest('.saved-search-row');
        const list = row.dataset.kind === 'searches' ? getSavedSearches() : getRecent();
        const e = list[Number(row.dataset.idx)];
        if (!e) return;
        if (btn.dataset.qact === 'go') applySearch(e, false);
        else if (btn.dataset.qact === 'back') applySearch(e, true);
        else if (btn.dataset.qact === 'star') toggleSaveSearch({ from: e.from, to: e.to, via: e.via || [], opts: e.opts || null });
    }

    async function refreshSaved(entry, manual) {
        if (refreshing.has(entry.id)) return;
        const c = entry.conn;
        const iso = (c.dep && c.dep.plannedIso) || '';
        if (!iso) return;
        refreshing.add(entry.id);
        const item = savedOverlay && savedOverlay.querySelector(`.saved-item[data-id="${CSS.escape(entry.id)}"]`);
        if (item) item.classList.add('refreshing');
        try {
            const p = new URLSearchParams(entry.search.params || '');
            p.delete('page'); p.delete('arrive');
            const t = new Date(iso); t.setMinutes(t.getMinutes() - 1);
            const pad = (n) => String(n).padStart(2, '0');
            p.set('date', `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())}`);
            p.set('time', `${pad(t.getHours())}:${pad(t.getMinutes())}`);
            const res = await fetch(`${A.apiBase}/routes?${p.toString()}`);
            const data = await res.json();
            if (!res.ok || !data || data.error) throw new Error((data && data.error) || 'Laden fehlgeschlagen');
            const conns = data.connections || [];
            const firstLeg = (x) => (x.legs || []).find(l => l.kind === 'transit') || {};
            const fresh = conns.find(x => x.key === entry.id) || conns.find(x => firstLeg(x).line === firstLeg(c).line &&
                (firstLeg(x).from || {}).plannedIso === (firstLeg(c).from || {}).plannedIso && (x.arr || {}).plannedIso === (c.arr || {}).plannedIso);
            const list = getSaved();
            const e2 = list.find(x => x.id === entry.id);
            if (e2) {
                if (fresh) { e2.conn = fresh; e2.updatedAt = Date.now(); e2.missing = false; }
                else e2.missing = true;
                putSaved(list);
            }
            if (manual) A.showToast(fresh ? 'Live-Stand aktualisiert' : 'Diese Fahrt steht so nicht mehr im Fahrplan', fresh ? 'success' : 'warning');
        } catch (err) {
            if (manual) A.showToast(err.message || 'Aktualisieren fehlgeschlagen', 'warning');
        } finally {
            refreshing.delete(entry.id);
            if (savedOverlay && !savedOverlay.hidden) renderSaved();
        }
    }

    function loadSaved(entry, reversed) {
        const s = entry.search;
        const from = reversed ? s.to : s.from, to = reversed ? s.from : s.to;
        A.setCurrentStation(from);
        setDest(to);
        const vs = (s.via || []).map(v => ({ station: { id: v.id, name: v.name, kind: v.kind }, text: v.name, stay: v.stay || 0 }));
        setVias(reversed ? vs.reverse() : vs);
        const useTime = !reversed && arrMs(entry.conn) > Date.now();      // upcoming or under way: exactly this trip
        const nowBtn = $('nowBtn');
        if (useTime) {
            const t = new Date(isoMs(entry.conn.dep.plannedIso)); t.setMinutes(t.getMinutes() - 1);
            const pad = (n) => String(n).padStart(2, '0');
            const di = $('depDate'), ti = $('depTime');
            if (di) { di.value = `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())}`; di.dispatchEvent(new Event('change')); }
            if (ti) { ti.value = `${pad(t.getHours())}:${pad(t.getMinutes())}`; ti.dispatchEvent(new Event('change')); }
        } else if (nowBtn && !A.isNowMode()) {
            nowBtn.click();
        }
        setTimeMode('dep');
        closeSaved();
        A.switchTab('departures');
        A.setPlanView('routes');
        search({ expandKey: useTime ? entry.id : null });
    }

    // ------------------------------------------------------------------
    // Init
    // ------------------------------------------------------------------
    function init() {
        if (A) return;
        A = window.MVBApp;
        if (!A) return;
        const di = $('destInput'), ds = $('destSuggestions'), dc = $('clearDest');
        if (di && ds) {
            A.setupAutocomplete(di, ds, dc, (st) => {
                destStation = st;
                updateMode();
                A.submit();
            }, () => A.submit());
            di.addEventListener('input', () => {
                if (destStation && di.value.trim() !== destStation.name) destStation = null;
                updateMode();
            });
        }
        if (dc) dc.addEventListener('click', () => {
            destStation = null;
            updateMode();
        });
        const sw = $('swapBtn');
        if (sw) sw.addEventListener('click', swap);
        const va = $('viaAddBtn');
        if (va) va.addEventListener('click', addVia);
        const sb = $('savedConnsBtn');
        if (sb) sb.addEventListener('click', () => openSaved());
        const ss = $('routesSaveSearch');
        if (ss) ss.addEventListener('click', () => toggleSaveSearch());
        updateSavedBadge();
        window.addEventListener('storage', (e) => { if (e.key === SAVED_KEY || e.key === SEARCH_KEY) { updateSavedBadge(); renderRecent(); } });
        renderVias();
        document.querySelectorAll('#timeModeGroup .plan-seg-btn').forEach(b => {
            b.addEventListener('click', () => {
                setTimeMode(b.dataset.timemode);
                if (state.params && hasDestination()) search();
            });
        });
        const e = $('routesEarlier'), l = $('routesLater'), r = $('routesRefreshBtn');
        if (e) e.addEventListener('click', () => state.earlier && search({ page: state.earlier, dir: 'earlier' }));
        if (l) l.addEventListener('click', () => state.later && search({ page: state.later, dir: 'later' }));
        if (r) r.addEventListener('click', () => {
            r.classList.add('spinning');
            Promise.resolve(hasDestination() ? search() : null).finally(() => setTimeout(() => r.classList.remove('spinning'), 400));
        });
        const si = $('stationInput');
        if (si) si.addEventListener('input', updateMode);
        document.addEventListener('mvb:settings', () => {
            if (applyingSearch) return;
            const view = $('planRoutes');
            if (view && !view.hidden && state.params && hasDestination()) search();
        });
        // live countdowns on the cards
        setInterval(() => {
            const view = $('planRoutes');
            if (!view || view.hidden || !state.conns.length || !A.isNowMode()) return;
            document.querySelectorAll('#routesList .route-card').forEach((cardEl, i) => {
                const c = state.conns[i];
                const span = cardEl.querySelector('.route-countdown');
                if (!c || !span) return;
                const m = minutesUntil(c.dep && c.dep.iso);
                if (m == null || m < 0) { span.textContent = 'weg'; span.classList.add('gone'); return; }
                span.textContent = m === 0 ? 'jetzt' : `in ${m} Min`;
                span.classList.toggle('soon', m <= 5);
            });
        }, 20000);
        renderRecent();
        renderQuickTimes();
        updateMode();
    }

    function renderQuickTimes() {
        const when = document.querySelector('.plan-when');
        if (!when || $('quickTimes')) return;
        const wrap = document.createElement('div');
        wrap.id = 'quickTimes';
        wrap.className = 'quick-times only-routes';
        wrap.setAttribute('role', 'group');
        wrap.setAttribute('aria-label', 'Schnell eine Zeit wählen');
        const opts = [['now', 'Jetzt'], [15, '+15 Min'], [30, '+30 Min'], [60, '+1 Std'], ['tomorrow', 'Morgen 7:00']];
        wrap.innerHTML = opts.map(([v, l]) => `<button type="button" class="quick-time" data-v="${v}">${l}</button>`).join('');
        when.parentNode.insertBefore(wrap, when.nextSibling);
        wrap.addEventListener('click', (e) => {
            const b = e.target.closest('.quick-time');
            if (!b) return;
            const v = b.dataset.v;
            const nowBtn = $('nowBtn');
            if (v === 'now') {
                if (nowBtn && !A.isNowMode()) nowBtn.click();
            } else {
                const d = new Date();
                if (v === 'tomorrow') { d.setDate(d.getDate() + 1); d.setHours(7, 0, 0, 0); }
                else d.setMinutes(d.getMinutes() + parseInt(v, 10));
                const pad = (n) => String(n).padStart(2, '0');
                const di = $('depDate'), ti = $('depTime');
                if (di) { di.value = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; di.dispatchEvent(new Event('change')); }
                if (ti) { ti.value = `${pad(d.getHours())}:${pad(d.getMinutes())}`; ti.dispatchEvent(new Event('change')); }
            }
            wrap.querySelectorAll('.quick-time').forEach(x => x.classList.toggle('on', x === b));
            if (hasDestination()) search();
        });
    }

    function onViewChange(view) {
        if (view === 'routes' && A && hasDestination() && !state.params && destStation) search();
        updateMode();
    }

    window.MVBRoutes = {
        search, hasDestination, setDest, onViewChange, getDest: () => destStation,
        getVias: () => activeVias().map(v => ({ id: v.station.id, name: v.station.name, stay: v.stay })),
        setVias: (list) => setVias((list || []).map(v => ({ station: v.id || v.name ? { id: v.id, name: v.name } : null, stay: v.stay || 0 }))),
        _pickVia: (i, st) => pickVia(i, st), addVia,
        openSaved, closeSaved, getSaved: () => getSaved(), getSavedSearches: () => getSavedSearches(),
        followTrip: (c) => A.openTripView(c, tripContext(c)),
    };

    if (window.MVBApp) init();
    else document.addEventListener('mvb:app-ready', init, { once: true });
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => { if (!A && window.MVBApp) init(); });
})();
