/* Nächste Haltestelle: Karte auf der Startseite + Schnellwahl "In der Nähe".
 * Der Standort wird nur für die Suche an den eigenen Server geschickt und nirgends gespeichert. */
(function () {
    'use strict';
    const card = document.getElementById('nearbyCard');
    const S = { status: 'idle', pos: null, stops: [], sel: 0, deps: null, at: 0, depAt: 0, busy: false };
    let depTimer = null;

    const app = () => window.MVBApp;
    const api = () => (app() && app().apiBase) || '/api';
    const esc = (t) => String(t == null ? '' : t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const short = (n) => String(n || '').replace(/^Magdeburg,\s*/, '').replace(/\s*\((Tram|Bus|Tram\/Bus)\)\s*$/i, '');
    const kindOf = (n) => { const m = /\((Tram|Bus|Tram\/Bus)\)\s*$/i.exec(n || ''); return m ? m[1] : ''; };
    const fmtDist = (m) => (m < 1000 ? `${Math.max(10, Math.round(m / 10) * 10)} m` : `${(m / 1000).toFixed(1).replace('.', ',')} km`);
    const homeVisible = () => { const a = document.getElementById('app'); return !a || (a.getAttribute('data-view') || 'home') === 'home'; };

    // ---------------------------------------------------------------- location
    function locate() {
        return new Promise((resolve, reject) => {
            if (!('geolocation' in navigator)) { reject({ code: 'unsupported' }); return; }
            navigator.geolocation.getCurrentPosition(
                p => resolve({ lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy }),
                e => reject({ code: e && e.code === 1 ? 'denied' : 'error' }),
                { enableHighAccuracy: true, timeout: 12000, maximumAge: 60000 });
        });
    }
    async function fetchStops(pos) {
        const r = await fetch(`${api()}/nearby?lat=${pos.lat.toFixed(5)}&lon=${pos.lon.toFixed(5)}&n=5`, { cache: 'no-store' });
        if (!r.ok) throw { code: 'error' };
        const j = await r.json();
        return Array.isArray(j.stops) ? j.stops : [];
    }
    async function fetchDeps(stop) {
        const r = await fetch(`${api()}/departures?station_id=${encodeURIComponent(stop.id)}&duration=60&station_name=${encodeURIComponent(stop.name)}`);
        const j = await r.json();
        return Array.isArray(j) ? j : [];
    }

    // ---------------------------------------------------------------- main flow
    async function refresh(opts = {}) {
        if (S.busy) return;
        S.busy = true;
        if (!opts.quiet || !S.stops.length) { S.status = 'locating'; render(); }
        try {
            S.pos = await locate();
            if (!opts.quiet || !S.stops.length) { S.status = 'loading'; render(); }
            const stops = await fetchStops(S.pos);
            const keep = S.stops[S.sel] && stops.findIndex(s => s.id === S.stops[S.sel].id);
            S.stops = stops;
            S.sel = opts.keepSel && keep > 0 ? keep : 0;
            S.at = Date.now();
            S.status = stops.length ? 'ok' : 'none';
            S.deps = null;
            render();
            if (stops.length) await loadDeps();
        } catch (e) {
            S.status = (e && e.code) || 'error';
            render();
        } finally {
            S.busy = false;
        }
    }
    async function loadDeps() {
        const st = S.stops[S.sel];
        if (!st) return;
        try { S.deps = await fetchDeps(st); } catch (e) { S.deps = []; }
        S.depAt = Date.now();
        render();
        clearTimeout(depTimer);
        depTimer = setTimeout(() => { if (S.status === 'ok' && homeVisible() && !document.hidden) loadDeps(); else depTimer = null; }, 60000);
    }
    function open(stop) {
        const a = app();
        if (!a || !stop) return;
        a.switchTab('departures');
        if (a.setPlanView) a.setPlanView('board');
        a.setCurrentStation({ id: stop.id, name: stop.name });
        a.submit();
    }

    // "In der Nähe" in the quick-select row: find and open the nearest stop straight away
    async function useNearest(btn) {
        if (btn) btn.classList.add('busy');
        try {
            const pos = await locate();
            const stops = await fetchStops(pos);
            if (!stops.length) throw { code: 'none' };
            S.pos = pos; S.stops = stops; S.sel = 0; S.at = Date.now(); S.status = 'ok'; S.deps = null;
            render();
            open(stops[0]);
            const t = app() && app().showToast;
            if (t) t(`📍 ${short(stops[0].name)} · ${fmtDist(stops[0].dist)} entfernt`);
        } catch (e) {
            const t = app() && app().showToast;
            const msg = e && e.code === 'denied' ? 'Standortzugriff ist blockiert – bitte in den Browser-Einstellungen erlauben.'
                : e && e.code === 'unsupported' ? 'Dein Gerät kann keinen Standort bestimmen.'
                : e && e.code === 'none' ? 'Keine Haltestelle in der Nähe gefunden.' : 'Standort gerade nicht verfügbar.';
            if (t) t(msg);
        } finally {
            if (btn) btn.classList.remove('busy');
        }
    }

    // ---------------------------------------------------------------- rendering
    function depMinutes(x) {
        const m = /^(\d{1,2}):(\d{2})/.exec(x.time || '');
        if (!m) return null;
        const t = new Date(); t.setHours(+m[1], +m[2] + (x.cancelled ? 0 : (x.delay || 0)), 0, 0);
        if (x.day_offset) t.setDate(t.getDate() + x.day_offset);
        return Math.round((t - Date.now()) / 60000);
    }
    function depRows() {
        if (S.deps === null) return '<div class="nb-deps nb-skel"><i></i><i></i><i></i></div>';
        const list = S.deps.map(d => ({ d, m: depMinutes(d) })).filter(x => x.m == null || x.m >= -1).slice(0, 4);
        if (!list.length) return '<p class="nb-empty">In der nächsten Stunde fährt hier nichts.</p>';
        const lum = (c) => (app() && app().getLuminance ? app().getLuminance(c) : 0);
        return '<ul class="nb-deps">' + list.map(({ d, m }) => {
            const color = d.lineColor || '#018e4a';
            const when = d.cancelled ? 'fällt aus' : m == null ? esc(d.time) : m <= 0 ? 'jetzt' : `${m} Min`;
            const delay = !d.cancelled && d.delay >= 1 ? `<span class="nb-delay${d.delay >= 5 ? ' late' : ''}">+${d.delay}</span>` : '';
            return `<li class="${d.cancelled ? 'cancelled' : ''}">
                <span class="nb-badge${lum(color) > 180 ? ' dark-text' : ''}" style="background:${esc(color)}">${esc(d.line)}</span>
                <span class="nb-dir">${esc(d.direction || '')}</span>
                <span class="nb-when">${when}${delay}</span></li>`;
        }).join('') + '</ul>';
    }
    function render() {
        if (!card) return;
        card.hidden = false;
        const head = (extra = '') => `<div class="nb-head"><span class="nb-ico"><svg class="ico" aria-hidden="true"><use href="#i-locate"/></svg></span>
            <span class="nb-label">Nächste Haltestelle</span>${extra}</div>`;
        const refreshBtn = '<button type="button" class="nb-refresh" data-nb="refresh" aria-label="Standort neu bestimmen" title="Standort neu bestimmen"><svg class="ico" aria-hidden="true"><use href="#i-refresh"/></svg></button>';
        let html = '';
        switch (S.status) {
            case 'locating':
            case 'loading':
                html = head() + `<p class="nb-wait"><span class="nb-spin"></span>${S.status === 'locating' ? 'Suche deinen Standort …' : 'Suche Haltestellen in der Nähe …'}</p>`;
                break;
            case 'ok': {
                const st = S.stops[S.sel];
                const others = S.stops.map((s, i) => ({ s, i })).filter(x => x.i !== S.sel).slice(0, 3);
                const kind = kindOf(st.name);
                html = head(refreshBtn) + `
                    <button type="button" class="nb-stop" data-nb="open" aria-label="Alle Abfahrten an ${esc(short(st.name))}">
                        <span class="nb-name">${esc(short(st.name))}${kind ? ` <small>${esc(kind)}</small>` : ''}</span>
                        <span class="nb-meta"><svg class="ico" aria-hidden="true"><use href="#i-walk"/></svg>${fmtDist(st.dist)} · ca. ${st.walk} Min zu Fuß</span>
                    </button>
                    ${depRows()}
                    <div class="nb-foot">
                        ${others.length ? `<div class="nb-others" aria-label="Weitere Haltestellen in der Nähe">${others.map(({ s, i }) =>
                            `<button type="button" class="nb-chip" data-nb="sel" data-i="${i}">${esc(short(s.name))}${kindOf(s.name) ? ` (${esc(kindOf(s.name))})` : ''}<small>${fmtDist(s.dist)}</small></button>`).join('')}</div>` : ''}
                        <button type="button" class="nb-all" data-nb="open">Alle Abfahrten<svg class="ico" aria-hidden="true"><use href="#i-arrow-right"/></svg></button>
                    </div>`;
                break;
            }
            case 'denied':
                html = head() + `<p class="nb-text">Der Standortzugriff ist blockiert. Erlaube ihn in den Einstellungen deines Browsers, dann klappt's.</p>
                    <button type="button" class="nb-go" data-nb="refresh">Nochmal versuchen</button>`;
                break;
            case 'unsupported':
                html = head() + '<p class="nb-text">Dein Gerät kann leider keinen Standort bestimmen.</p>';
                break;
            case 'none':
                html = head(refreshBtn) + '<p class="nb-text">Keine Haltestelle im Umkreis von 2 km gefunden.</p>';
                break;
            case 'error':
                html = head() + `<p class="nb-text">Standort oder Haltestellen gerade nicht verfügbar.</p>
                    <button type="button" class="nb-go" data-nb="refresh">Nochmal versuchen</button>`;
                break;
            default:
                html = head() + `<p class="nb-text">Finde die Haltestelle in deiner Nähe – mit den nächsten Abfahrten.</p>
                    <button type="button" class="nb-go" data-nb="refresh"><svg class="ico" aria-hidden="true"><use href="#i-pin"/></svg>Standort verwenden</button>
                    <p class="nb-note">Dein Standort wird nur für die Suche verwendet und nicht gespeichert.</p>`;
        }
        card.className = `nearby-card glass-card nb-${S.status}`;
        card.innerHTML = html;
    }

    if (card) card.addEventListener('click', (e) => {
        const b = e.target.closest('[data-nb]');
        if (!b) return;
        const what = b.dataset.nb;
        if (what === 'refresh') refresh();
        else if (what === 'open') open(S.stops[S.sel]);
        else if (what === 'sel') {
            S.sel = parseInt(b.dataset.i, 10) || 0;
            S.deps = null;
            render();
            loadDeps();
        }
    });

    // back on the start page: refresh if the last position is old (only once the user has allowed it)
    function onView() {
        if (!homeVisible() || document.hidden) return;
        if (S.status === 'ok' && Date.now() - S.at > 2 * 60000) refresh({ quiet: true, keepSel: true });
        else if (S.status === 'ok' && Date.now() - S.depAt > 60000) loadDeps();
    }
    function start() {
        render();
        // already allowed earlier? then show it right away, without asking
        if (navigator.permissions && navigator.permissions.query) {
            navigator.permissions.query({ name: 'geolocation' }).then(p => {
                if (p.state === 'granted') refresh();
                else if (p.state === 'denied') { S.status = 'denied'; render(); }
            }).catch(() => { /* ignore */ });
        }
        const a = document.getElementById('app');
        if (a) new MutationObserver(onView).observe(a, { attributes: true, attributeFilter: ['data-view'] });
        document.addEventListener('visibilitychange', onView);
    }

    window.MVBNearby = { useNearest, refresh };
    if (window.MVBApp) start();
    else document.addEventListener('mvb:app-ready', start, { once: true });
})();
