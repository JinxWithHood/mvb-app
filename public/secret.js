/* Magdeburg Mobil — FiF Secret 🚋💚
   Wer das richtige Wort in die Suchleiste tippt (Haltestelle oder Ziel), bekommt:
   grünes Signal → eine Bahn fährt durchs Bild und zieht die Seite grün-blau nach →
   ein Fahrschein mit dem Foto von Wagen 1404 → der FiF-Modus bleibt an, bis man ihn ausschaltet.
   Das Wort steht hier nur als SHA-256-Hash – kein Spoiler im Quelltext. */
(function () {
    'use strict';

    const HASH = '4dfcdb46e07f11685bf52d6121ea893f8ab84dc1e089b1dfcae3161b2d416143';
    const LEN = 16;
    const IMG = 'assets/secret-1404.jpg';
    const KEY = 'fif_mode';
    let busy = false;

    async function sha256(text) {
        if (!window.crypto || !crypto.subtle) return '';
        const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
        return Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, '0')).join('');
    }

    async function matches(raw) {
        const v = String(raw || '').trim().toLowerCase();
        for (const cand of new Set([v, v.replace(/\s+/g, '')])) {
            if (cand.length >= LEN && (await sha256(cand.slice(-LEN))) === HASH) return true;
        }
        return false;
    }

    function el(tag, cls, html) {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (html) e.innerHTML = html;
        return e;
    }

    const reduced = () => window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
    const app = () => document.getElementById('app') || document.body;

    // a plain modern low-floor tram, drawn here (no photo) for the drive-by
    const TRAM_SVG = `<svg viewBox="0 0 520 90" aria-hidden="true">
        <defs><linearGradient id="fifBody" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f8fafc"/><stop offset="1" stop-color="#d9e2e7"/></linearGradient></defs>
        <path d="M250 4v10M232 4h36" stroke="#94a3b8" stroke-width="3" stroke-linecap="round"/>
        <path d="M18 20h470c14 0 26 10 28 24l2 26H12l-2-30c0-11 4-20 8-20z" fill="url(#fifBody)" stroke="#0f172a" stroke-width="2"/>
        <path d="M12 62h506" stroke="#16a34a" stroke-width="7"/>
        <path d="M12 69h506" stroke="#0ea5a4" stroke-width="3"/>
        ${[0, 1, 2, 3, 4].map(i => `<rect x="${40 + i * 92}" y="28" width="${i === 4 ? 60 : 70}" height="24" rx="4" fill="#0f2a33"/>`).join('')}
        <path d="M486 26c12 2 22 10 24 22h-24z" fill="#0f2a33"/>
        ${[0, 1, 2, 3].map(i => `<path d="M${120 + i * 92} 20v50" stroke="#94a3b8" stroke-width="1.5"/>`).join('')}
        <circle cx="508" cy="58" r="3.5" fill="#fef9c3"/>
        ${[70, 180, 340, 450].map(x => `<circle cx="${x}" cy="76" r="9" fill="#1e293b"/><circle cx="${x}" cy="76" r="3.5" fill="#94a3b8"/>`).join('')}
        <text x="455" y="45" font-family="Inter, system-ui, sans-serif" font-size="13" font-weight="800" fill="#4ade80">FiF</text>
      </svg>`;

    function setMode(on) {
        app().classList.toggle('fif-mode', on);
        try { if (on) localStorage.setItem(KEY, '1'); else localStorage.removeItem(KEY); } catch (e) { /* ignore */ }
        const meta = document.querySelector('meta[name="theme-color"]');
        if (meta) {
            const a = app();
            meta.setAttribute('content', on ? '#065f46'
                : a.classList.contains('theme-jinx') ? '#10081e' : a.classList.contains('theme-dark') ? '#041c10' : '#018e4a');
        }
        on ? showPill() : hidePill();
    }

    function showPill() {
        if (document.querySelector('.fif-pill')) return;
        const pill = el('button', 'fif-pill', '<span class="fif-pill-dot"></span>FiF-Modus<span class="fif-pill-off">aus</span>');
        pill.type = 'button';
        pill.title = 'FiF-Modus ausschalten';
        pill.addEventListener('click', () => {
            const a = app();
            a.classList.add('fif-leaving');
            setTimeout(() => { a.classList.remove('fif-leaving'); setMode(false); }, 600);
        });
        document.body.appendChild(pill);
        requestAnimationFrame(() => requestAnimationFrame(() => pill.classList.add('on')));
    }

    function hidePill() {
        const p = document.querySelector('.fif-pill');
        if (!p) return;
        p.classList.remove('on');
        setTimeout(() => p.remove(), 400);
    }

    function ticket() {
        const now = new Date();
        const when = now.toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' }) + ' · '
            + now.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' }) + ' Uhr';
        const wrap = el('div', 'fif-ticket-wrap', `
            <figure class="fif-ticket" role="dialog" aria-modal="true" aria-label="FiF Secret gefunden">
              <div class="fif-photo"><img src="${IMG}" alt="MVB-Straßenbahn 1404 in einer Wendeschleife" decoding="async">
                <span class="fif-stamp" aria-hidden="true"><b>FiF</b><small>entwertet</small></span></div>
              <figcaption class="fif-body">
                <div class="fif-row"><span class="fif-kicker">Geheimfahrschein</span><span class="fif-no">Nr. 1404</span></div>
                <strong class="fif-title">Du hast das FiF Secret gefunden 💚</strong>
                <dl class="fif-facts">
                  <div><dt>Wagen</dt><dd>1404</dd></div>
                  <div><dt>Typ</dt><dd>Flexity</dd></div>
                  <div><dt>Gültig</dt><dd>für immer</dd></div>
                </dl>
                <div class="fif-foot"><span>${when}</span><button type="button" class="fif-close">Einsteigen</button></div>
              </figcaption>
            </figure>`);
        return wrap;
    }

    function fire() {
        if (busy) return;
        busy = true;
        if (navigator.vibrate) { try { navigator.vibrate([60, 40, 60, 40, 160]); } catch (e) { /* ignore */ } }
        const stage = el('div', 'fif-stage', `
            <div class="fif-signal" aria-hidden="true"><span></span><span></span><span class="go"></span></div>
            <div class="fif-sweep" aria-hidden="true"></div>
            <div class="fif-tram" aria-hidden="true">${TRAM_SVG}</div>`);
        document.body.appendChild(stage);
        const quick = reduced();
        requestAnimationFrame(() => requestAnimationFrame(() => stage.classList.add('signal')));
        setTimeout(() => stage.classList.add('drive'), quick ? 50 : 900);              // signal → tram drives in
        setTimeout(() => setMode(true), quick ? 100 : 1700);                           // the page turns green-blue behind it
        setTimeout(() => {
            stage.classList.add('done');
            const t = ticket();
            const close = () => {
                t.classList.remove('on');
                setTimeout(() => t.remove(), 500);
                document.removeEventListener('keydown', onEsc, true);
                busy = false;
            };
            const onEsc = (e) => { if (e.key === 'Escape') close(); };
            t.addEventListener('click', (e) => { if (e.target === t || e.target.closest('.fif-close')) close(); });
            document.addEventListener('keydown', onEsc, true);
            const img = t.querySelector('img');
            const show = () => {
                document.body.appendChild(t);
                requestAnimationFrame(() => requestAnimationFrame(() => t.classList.add('on')));
                const b = t.querySelector('.fif-close'); if (b) b.focus({ preventScroll: true });
            };
            if (img.complete) show(); else { img.onload = show; img.onerror = show; }
            setTimeout(() => stage.remove(), 900);
        }, quick ? 200 : 2900);
    }

    // only the search bar (Haltestelle / Ziel) – on-screen and physical keyboards both send input events
    document.addEventListener('input', async (e) => {
        const t = e.target;
        if (!t || t.tagName !== 'INPUT' || !t.closest('#unifiedSearchWidget') || busy) return;
        if (!(await matches(t.value))) return;
        t.value = '';                                    // no search runs for the word
        t.dispatchEvent(new Event('input', { bubbles: true }));
        t.blur();
        fire();
    }, true);

    // FiF-Modus stays on after a reload
    let stored = false;
    try { stored = localStorage.getItem(KEY) === '1'; } catch (e) { /* ignore */ }
    if (stored) {
        const on = () => setMode(true);
        if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', on); else on();
    }

    window.MVBSecretFiF = { play: fire, off: () => setMode(false) };
})();
