/* Nächste Haltestelle – "In der Nähe" in der Schnellwahl der Abfahrten.
 * Ein Tipp schaltet das Folgen ein: die App nimmt die nächste Haltestelle und wechselt sie in der
 * Live-Abfahrtsliste automatisch, wenn du dich bewegst und eine andere Haltestelle näher ist.
 * Nochmal tippen (oder selbst eine andere Haltestelle wählen) schaltet es aus.
 * Der Standort geht nur für die Suche an den eigenen Server und wird nirgends gespeichert. */
(function () {
    'use strict';
    const KEY = 'nearby_follow';
    const MIN_MOVE = 40;          // m: ask again only after moving this far …
    const MIN_GAP = 25000;        // … and not more often than this
    const SWITCH_MARGIN = 40;     // m: the new stop must be this much closer than the current one …
    const SWITCH_CONFIRM = 2;     // … in this many checks in a row (GPS jumps around)

    const S = { on: false, watch: null, last: null, lastAt: 0, autoId: null, cand: null, candN: 0, busy: false };
    const app = () => window.MVBApp;
    const api = () => (app() && app().apiBase) || '/api';
    const store = { get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }, set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } } };
    const short = (n) => String(n || '').replace(/^Magdeburg,\s*/, '').replace(/\s*\((Tram|Bus|Tram\/Bus)\)\s*$/i, '');
    const fmtDist = (m) => (m < 1000 ? `${Math.max(10, Math.round(m / 10) * 10)} m` : `${(m / 1000).toFixed(1).replace('.', ',')} km`);
    const toast = (msg, type) => { const a = app(); if (a && a.showToast) a.showToast(msg, type); };
    function dist(a, b) {
        const p = Math.PI / 180;
        const h = Math.sin((b.lat - a.lat) * p / 2) ** 2 + Math.cos(a.lat * p) * Math.cos(b.lat * p) * Math.sin((b.lon - a.lon) * p / 2) ** 2;
        return 12742000 * Math.asin(Math.sqrt(h));
    }

    async function fetchStops(pos) {
        const r = await fetch(`${api()}/nearby?lat=${pos.lat.toFixed(5)}&lon=${pos.lon.toFixed(5)}&n=5`, { cache: 'no-store' });
        if (!r.ok) throw new Error('nearby');
        const j = await r.json();
        return Array.isArray(j.stops) ? j.stops : [];
    }

    // ------------------------------------------------------------------ show a stop in the live list
    const onBoard = () => app() && (!app().getPlanView || app().getPlanView() === 'board');
    const viewIs = (v) => { const el = document.getElementById('app'); return el && el.getAttribute('data-view') === v; };
    function showStop(stop, first) {
        const a = app();
        if (!a || !stop) return;
        S.autoId = String(stop.id);
        a.setCurrentStation({ id: stop.id, name: stop.name });
        if (first) {                                   // switched on: open the departures
            a.switchTab('departures');
            if (a.setPlanView) a.setPlanView('board');
            a.submit();
            toast(`📍 ${short(stop.name)} · ${fmtDist(stop.dist)} entfernt`);
        } else {                                       // moved on: change the list in place
            a.fetchDepartures(!viewIs('departures'));
            toast(`📍 Nächste Haltestelle jetzt: ${short(stop.name)}`);
        }
        badge();
    }

    // ------------------------------------------------------------------ following
    async function check(pos, first) {
        if (!S.on || S.busy) return;
        const now = Date.now();
        if (!first && S.last && dist(S.last, pos) < MIN_MOVE && now - S.lastAt < 5 * 60000) return;
        if (!first && now - S.lastAt < MIN_GAP) return;
        S.busy = true;
        S.last = pos; S.lastAt = now;
        try {
            const stops = await fetchStops(pos);
            if (!S.on) return;
            if (!stops.length) { if (first) { toast('Keine Haltestelle in der Nähe gefunden.', 'warning'); stop(); } return; }
            if (first) { showStop(stops[0], true); return; }
            // you picked another stop yourself (or are planning a route): leave it alone
            const cur = app() && app().getCurrentStation();
            if (!onBoard()) return;
            if (cur && S.autoId && String(cur.id) !== S.autoId) { stop(true); return; }
            const best = stops[0];
            if (String(best.id) === S.autoId) { S.cand = null; S.candN = 0; return; }
            const curStop = stops.find(s => String(s.id) === S.autoId);
            const curDist = curStop ? curStop.dist : Infinity;
            if (curDist - best.dist < SWITCH_MARGIN) { S.cand = null; S.candN = 0; return; }
            S.candN = S.cand === best.id ? S.candN + 1 : 1;
            S.cand = best.id;
            if (S.candN >= SWITCH_CONFIRM) { S.cand = null; S.candN = 0; showStop(best, false); }
        } catch (e) {
            if (first) { toast('Standort gerade nicht verfügbar.', 'warning'); stop(); }
        } finally {
            S.busy = false;
        }
    }
    function startWatch() {
        if (S.watch != null || !('geolocation' in navigator)) return;
        S.watch = navigator.geolocation.watchPosition(
            p => check({ lat: p.coords.latitude, lon: p.coords.longitude }, false),
            e => { if (e && e.code === 1) { toast('Standortzugriff ist blockiert – bitte in den Browser-Einstellungen erlauben.', 'warning'); stop(); } },
            { enableHighAccuracy: true, maximumAge: 15000, timeout: 30000 });
    }
    function stopWatch() {
        if (S.watch != null && navigator.geolocation) navigator.geolocation.clearWatch(S.watch);
        S.watch = null;
    }

    function start(silent) {
        if (!('geolocation' in navigator)) { toast('Dein Gerät kann keinen Standort bestimmen.', 'warning'); return; }
        S.on = true;
        store.set(KEY, 'on');
        chips();
        navigator.geolocation.getCurrentPosition(
            p => {
                if (!S.on) return;
                const pos = { lat: p.coords.latitude, lon: p.coords.longitude };
                if (silent) adopt(pos); else check(pos, true);
                startWatch();
            },
            e => { toast(e && e.code === 1 ? 'Standortzugriff ist blockiert – bitte in den Browser-Einstellungen erlauben.' : 'Standort gerade nicht verfügbar.', 'warning'); stop(); },
            { enableHighAccuracy: true, timeout: 12000, maximumAge: 30000 });
    }
    // after a restart with following on: take the nearest stop quietly, without jumping to another tab
    async function adopt(pos) {
        S.last = pos; S.lastAt = Date.now();
        try {
            const stops = await fetchStops(pos);
            if (!S.on || !stops.length) return;
            const a = app();
            S.autoId = String(stops[0].id);
            a.setCurrentStation({ id: stops[0].id, name: stops[0].name });
            a.fetchDepartures(!viewIs('departures'));
            badge();
        } catch (e) { /* try again on the next move */ }
    }
    function stop(byUser) {
        S.on = false;
        stopWatch();
        store.set(KEY, 'off');
        S.autoId = null; S.cand = null; S.candN = 0;
        chips(); badge();
        if (byUser) toast('📍 Folgen aus – du hast eine andere Haltestelle gewählt.');
    }
    function toggle() {
        if (S.on) { stop(); toast('📍 Die Haltestelle folgt dir nicht mehr.'); }
        else start(false);
    }

    // ------------------------------------------------------------------ UI: chip state + label at the board title
    function chips() {
        document.querySelectorAll('.nearby-chip').forEach(c => {
            c.classList.toggle('on', S.on);
            c.setAttribute('aria-pressed', String(S.on));
            c.title = S.on ? 'Folgt deinem Standort – tippen zum Ausschalten' : 'Nächste Haltestelle, folgt deinem Standort';
        });
    }
    function badge() {
        const title = document.getElementById('boardStationName');
        if (!title) return;
        let b = document.getElementById('boardFollow');
        if (!b) {
            b = document.createElement('span');
            b.id = 'boardFollow';
            b.className = 'board-follow';
            b.innerHTML = '<svg class="ico" aria-hidden="true"><use href="#i-locate"/></svg>folgt dir';
            title.insertAdjacentElement('afterend', b);
        }
        const cur = app() && app().getCurrentStation();
        b.hidden = !(S.on && cur && String(cur.id) === S.autoId);
    }
    // you picked another stop yourself → following stops right away
    const titleEl = document.getElementById('boardStationName');
    if (titleEl) new MutationObserver(() => {
        const cur = app() && app().getCurrentStation();
        if (S.on && S.autoId && cur && String(cur.id) !== S.autoId && onBoard()) stop(true);
        else badge();
    }).observe(titleEl, { childList: true, characterData: true, subtree: true });
    // the app redraws the quick-select row now and then: keep the chip state
    const row = document.getElementById('quickStations');
    if (row) new MutationObserver(chips).observe(row, { childList: true });

    // save battery: no GPS while the app is in the background
    document.addEventListener('visibilitychange', () => {
        if (!S.on) return;
        if (document.hidden) stopWatch(); else startWatch();
    });

    function init() {
        if (store.get(KEY) === 'on' && navigator.permissions && navigator.permissions.query) {
            navigator.permissions.query({ name: 'geolocation' }).then(p => {
                if (p.state === 'granted') start(true); else store.set(KEY, 'off');
            }).catch(() => { /* ignore */ });
        }
        chips();
    }

    window.MVBNearby = { toggle, useNearest: toggle, isOn: () => S.on, _check: (lat, lon) => check({ lat, lon }, false), _state: S };
    if (window.MVBApp) init();
    else document.addEventListener('mvb:app-ready', init, { once: true });
})();
