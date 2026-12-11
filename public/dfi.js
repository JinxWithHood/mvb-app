/* =====================================================================
   DFI-Anzeigetafel – Abfahrten wie auf der LED-Tafel an der Haltestelle
   (bernsteinfarbene Punktmatrix: Linie · Ziel · Abfahrt in Minuten)
   Umschaltbar Tafel / Liste, Wahl wird gemerkt. Zeilen sind klickbar
   (öffnen den Live-Verlauf wie in der Liste).
   ===================================================================== */
(function () {
    'use strict';

    const KEY = 'dep_view';
    const MAX_ROWS = 5;            // like the real board: the next five
    let last = null;               // { el, deps, opts } for the minute ticker
    let ticker = null;

    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const view = () => { try { return localStorage.getItem(KEY) || 'dfi'; } catch (e) { return 'dfi'; } };
    const active = () => view() === 'dfi';

    function setView(v) {
        try { localStorage.setItem(KEY, v); } catch (e) { /* private mode */ }
        syncToggle();
        document.dispatchEvent(new CustomEvent('mvb:depview', { detail: v }));
    }

    function syncToggle() {
        document.querySelectorAll('.dfi-toggle [data-dview]').forEach(b => {
            const on = b.dataset.dview === view();
            b.classList.toggle('active', on);
            b.setAttribute('aria-pressed', String(on));
        });
    }

    /* "Str 9" -> "9", "Bus 73" -> "73", "S1" stays */
    function lineText(dep) {
        let l = String(dep.line || '').trim();
        l = l.replace(/^(str(aßenbahn)?|tram|bus|stb|sev)\s*/i, '');
        return l || String(dep.line || '');
    }

    /* destination as the tafel writes it: without "Magdeburg, ", Hbf short */
    function destText(dep) {
        let d = String(dep.direction || '').trim();
        d = d.replace(/^Magdeburg[, ]+(?=\S)/, '').replace(/, Magdeburg$/, '');
        d = d.replace(/Hauptbahnhof/g, 'Hbf');
        return d;
    }

    function platformOf(dep) {
        const p = String(dep.platform || '').replace(/^(gleis|gl\.?|steig|bstg\.?|bussteig)\s*/i, '').trim();
        return p;
    }

    function depMinutes(dep, now) {
        if (!dep.time) return null;
        const [h, m] = dep.time.split(':').map(Number);
        const d = new Date(now);
        d.setHours(h, m, 0, 0);
        if (dep.day_offset) d.setDate(d.getDate() + dep.day_offset);
        else if (now.getHours() - h > 18) d.setDate(d.getDate() + 1);
        else if (h - now.getHours() > 18) d.setDate(d.getDate() - 1);
        const actual = d.getTime() + (dep.delay || 0) * 60000;
        return { mins: Math.floor((actual - now.getTime()) / 60000), at: new Date(actual) };
    }

    const diverted = (dep) => !!(dep.isDiverted || (dep.diversion && dep.diversion.isDiverted));
    const noRealtime = (dep) => dep.delay === null || dep.delay === undefined;

    function whenText(dep, nowMode, now) {
        if (dep.cancelled && !diverted(dep)) return { txt: 'fällt aus', cls: 'out' };
        const r = depMinutes(dep, now);
        if (!r) return { txt: dep.time || '', cls: '' };
        const hhmm = `${String(r.at.getHours()).padStart(2, '0')}:${String(r.at.getMinutes()).padStart(2, '0')}`;
        if (!nowMode || r.mins >= 60) return { txt: hhmm, cls: 'clock' };
        if (r.mins <= 0) return { txt: 'sofort', cls: 'now' };
        return { txt: `${r.mins} min`, cls: '' };
    }

    function clockText(d) {
        return `${String(d.getHours()).padStart(2, '0')}<i class="dfi-colon">:</i>${String(d.getMinutes()).padStart(2, '0')}`;
    }

    function render(el, deps, opts) {
        opts = opts || {};
        last = { el, deps, opts };
        const now = new Date();
        const nowMode = opts.nowMode !== false;
        const station = String((opts.station && opts.station.name) || '').replace(/^Magdeburg,\s*/, '');
        // like the real board: cancelled trips simply don't appear, order = actual departure
        const order = (d) => { const r = depMinutes(d, now); return r ? r.at.getTime() : 0; };
        const live = deps.filter(d => !(d.cancelled && !diverted(d))).sort((a, b) => order(a) - order(b));
        // one board per Bussteig (as at the stop), each with the next 5
        const plats = [...new Set(live.map(platformOf))].sort((a, b) => (a === '') - (b === '') || a.localeCompare(b, 'de', { numeric: true }));
        const groups = plats.length ? plats.map(p => ({ p, deps: live.filter(d => platformOf(d) === p) })) : [{ p: '', deps: [] }];

        el.innerHTML = '';
        el.classList.add('is-dfi');
        const wrap = document.createElement('div');
        wrap.className = 'dfi-wrap' + (groups.length > 1 ? ' multi' : '');
        groups.forEach(g => {
            const train = g.deps.length && g.deps.every(d => ['regional', 'express', 'sbahn', 'hsb'].includes(d.type));
            const platLabel = g.p ? `${train ? 'Gl.' : 'Bstg.'} ${g.p}` : '';
            const board = document.createElement('div');
            board.className = 'dfi';
            board.setAttribute('role', 'table');
            board.setAttribute('aria-label', `Anzeigetafel ${station}${platLabel ? ' ' + platLabel : ''}`);
            board.innerHTML = `
                <div class="dfi-screen">
                    <div class="dfi-head" role="row">
                        <span class="dfi-stop" role="columnheader">${esc(station)}${platLabel ? ` ${esc(platLabel)}` : ''}</span>
                        <span class="dfi-clock" aria-hidden="true">${clockText(now)}</span>
                    </div>
                    <div class="dfi-cols" role="row" aria-hidden="true"><span>Linie</span><span>Ziel</span><span>Abfahrt</span></div>
                    <div class="dfi-rows"></div>
                </div>`;
            const list = board.querySelector('.dfi-rows');
            const rows = g.deps.slice(0, MAX_ROWS);
            if (!rows.length) list.innerHTML = '<div class="dfi-empty">Zur Zeit keine Abfahrten</div>';
            rows.forEach((dep, i) => {
                const w = whenText(dep, nowMode, now);
                const r = document.createElement('button');
                r.type = 'button';
                r.className = 'dfi-row' + (w.cls ? ' is-' + w.cls : '');
                r.setAttribute('role', 'row');
                r.style.setProperty('--i', i);
                // the board itself stays plain (like the real one) – details for screen readers / tooltip
                const parts = [`Linie ${lineText(dep)} nach ${destText(dep)}`, w.txt];
                if (dep.delay > 0) parts.push(`${dep.delay} Minuten Verspätung, geplant ${dep.time}`);
                if (dep.delay < 0) parts.push(`${-dep.delay} Minuten früher, geplant ${dep.time}`);
                if (noRealtime(dep)) parts.push(`keine Echtzeit`);
                if (diverted(dep)) parts.push('Umleitung');
                if (dep.type === 'sev' || dep.isSEV) parts.push('Schienenersatzverkehr');
                r.setAttribute('aria-label', parts.join(', ') + '. Live-Verlauf öffnen');
                r.title = `Planmäßig ${dep.time}${dep.delay ? ` · ${dep.delay > 0 ? '+' : ''}${dep.delay} Min` : ''} – tippen für den Live-Verlauf`;
                r.dataset.idx = String(deps.indexOf(dep));
                r.innerHTML = `<span class="dfi-line">${esc(lineText(dep))}</span>`
                    + `<span class="dfi-dest"><span>${esc(destText(dep))}</span></span>`
                    + `<span class="dfi-min">${esc(w.txt)}</span>`;
                r.addEventListener('click', () => opts.onSelect && opts.onSelect(dep));
                list.appendChild(r);
            });
            wrap.appendChild(board);
            markOverflow(board);
        });
        el.appendChild(wrap);
        startTicker();
    }

    /* long destinations scroll like on the real board instead of being cut */
    function markOverflow(board) {
        requestAnimationFrame(() => {
            board.querySelectorAll('.dfi-dest').forEach(d => {
                const inner = d.firstElementChild;
                const over = inner && inner.scrollWidth - d.clientWidth;
                d.classList.toggle('scroll', over > 4);
                if (over > 4) d.style.setProperty('--over', `${-over - 6}px`);
            });
        });
    }

    function startTicker() {
        if (ticker) return;
        ticker = setInterval(() => {
            if (!last || !document.body.contains(last.el) || !active()) return;
            const now = new Date();
            last.el.querySelectorAll('.dfi-clock').forEach(c => { c.innerHTML = clockText(now); });
            last.el.querySelectorAll('.dfi-row').forEach(r => {
                const dep = last.deps[Number(r.dataset.idx)];
                if (!dep) return;
                const w = whenText(dep, last.opts.nowMode !== false, now);
                const m = r.querySelector('.dfi-min');
                if (m && m.textContent !== w.txt) m.textContent = w.txt;
                r.classList.toggle('is-now', w.cls === 'now');
            });
        }, 10000);
    }

    document.addEventListener('click', (e) => {
        const b = e.target.closest('.dfi-toggle [data-dview]');
        if (b) setView(b.dataset.dview);
    });
    document.addEventListener('DOMContentLoaded', syncToggle);
    window.addEventListener('resize', () => { if (last && active()) last.el.querySelectorAll('.dfi').forEach(markOverflow); });

    window.MVBDfi = { active, render, setView, view };
})();
