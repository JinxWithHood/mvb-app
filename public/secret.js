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

    // the app's own Flexity picture (side view) – it drives right → left
    const TRAM_IMG = '<img src="assets/tram_mvb.webp" alt="" decoding="async">';

    function activate() {
        try { localStorage.setItem('fif_unlocked', 'true'); } catch (e) { /* ignore */ }
        if (window.MVBApp && window.MVBApp.applyTheme) window.MVBApp.applyTheme('fif');
    }

    // signal → a curtain closes over the page → the Flexity drives in from the right; behind its tail the
    // curtain opens again and the page underneath is already in the FiF design
    function fire() {
        if (busy) return;
        busy = true;
        if (navigator.vibrate) { try { navigator.vibrate([60, 40, 60, 40, 160]); } catch (e) { /* ignore */ } }
        const stage = el('div', 'fif-stage', `
            <div class="fif-curtain" aria-hidden="true"></div>
            <div class="fif-signal" aria-hidden="true"><span></span><span></span><span class="go"></span></div>
            <div class="fif-rail" aria-hidden="true"></div>
            <div class="fif-tram" aria-hidden="true">${TRAM_IMG}</div>`);
        document.body.appendChild(stage);
        const curtain = stage.querySelector('.fif-curtain');
        const tram = stage.querySelector('.fif-tram');
        const end = () => {
            stage.classList.add('done');
            if (window.MVBApp && window.MVBApp.showToast) window.MVBApp.showToast('🚋💚 FiF Secret aktiviert! 💚🚋', 'success');
            setTimeout(() => { stage.remove(); busy = false; }, 700);
        };
        if (reduced()) { activate(); stage.classList.add('signal'); setTimeout(end, 400); return; }
        requestAnimationFrame(() => requestAnimationFrame(() => stage.classList.add('signal')));
        setTimeout(() => {
            stage.classList.add('drive');
            activate();                                   // hidden under the curtain for now
            const vw = window.innerWidth;
            const len = tram.getBoundingClientRect().width;
            const dist = vw + len + 40;
            const dur = Math.min(3600, 1900 + len * 0.9);
            const ease = (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);
            const t0 = performance.now();
            const step = (now) => {
                const p = Math.min(1, (now - t0) / dur);
                const x = vw - dist * ease(p);            // left edge of the tram
                tram.style.transform = `translate3d(${x}px, 0, 0)`;
                const tail = Math.max(0, Math.min(vw, x + len));
                curtain.style.clipPath = `inset(0 ${vw - tail}px 0 0)`;   // open behind the tram
                if (p < 1) requestAnimationFrame(step); else end();
            };
            requestAnimationFrame(step);
        }, 1000);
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
