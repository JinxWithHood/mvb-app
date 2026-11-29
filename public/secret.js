/* Magdeburg Mobil — FiF Secret 🚋💚
   Wer das richtige Wort in die Suchleiste tippt (Haltestelle oder Ziel), bekommt:
   grünes Signal → eine Bahn fährt durchs Bild → dahinter erscheint das FiF-Design (wie Jinx ein
   eigenes Farbschema, mit Wagen 1404 im Hintergrund). Zurück geht's über den Farbschema-Knopf.
   Das Wort steht hier nur als SHA-256-Hash – kein Spoiler im Quelltext. */
(function () {
    'use strict';

    // [SHA-256 of the last n characters (lower case, no spaces), n] – the current word and the old one from October
    const WORDS = [
        ['f0330fbc7ca69748b80957a082fd99bcfd64a32a196f473f5942a42012f8663b', 21],
        ['4dfcdb46e07f11685bf52d6121ea893f8ab84dc1e089b1dfcae3161b2d416143', 16],
    ];
    let busy = false;

    async function sha256(text) {
        if (!window.crypto || !crypto.subtle) return '';
        const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
        return Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, '0')).join('');
    }

    async function matches(raw) {
        const v = String(raw || '').trim().toLowerCase();
        for (const cand of new Set([v, v.replace(/\s+/g, '')])) {
            for (const [hash, n] of WORDS) {
                if (cand.length >= n && (await sha256(cand.slice(-n))) === hash) return true;
            }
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

    function activate() {
        try { localStorage.setItem('fif_unlocked', 'true'); } catch (e) { /* ignore */ }
        if (window.MVBApp && window.MVBApp.applyTheme) window.MVBApp.applyTheme('fif');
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
        setTimeout(activate, quick ? 100 : 1900);                                      // the FiF theme appears behind it
        setTimeout(() => {
            stage.classList.add('done');
            if (window.MVBApp && window.MVBApp.showToast) window.MVBApp.showToast('🚋💚 FiF Secret aktiviert! 💚🚋', 'success');
            setTimeout(() => { stage.remove(); busy = false; }, 900);
        }, quick ? 200 : 3000);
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

    // the old "FiF-Modus" (before it became a theme) → switch to the theme once
    try {
        if (localStorage.getItem('fif_mode') === '1') {
            localStorage.removeItem('fif_mode');
            const go = () => activate();
            if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', go); else setTimeout(go, 0);
        }
    } catch (e) { /* ignore */ }

    window.MVBSecretFiF = { play: fire };
})();
