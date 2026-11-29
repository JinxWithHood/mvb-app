/* Magdeburg Mobil — Blau-Weiß Secret ⚽💙
   Das richtige Wort in der Suchleiste (Haltestelle oder Ziel) → Flutlicht an, „Steig ein, …“,
   ein blau-weißer Streifen-Wisch zieht von rechts nach links durchs Bild, dahinter erscheint das Blau-Weiß-Design.
   Das Wort steht hier nur als SHA-256-Hash. */
(function () {
    'use strict';

    const HASH = 'bbce58f4a51d05bdc3db5298f323acdd8956ea2ef429abbd187b52dde06115c6';
    const LEN = 21;
    let busy = false;

    async function sha256(text) {
        if (!window.crypto || !crypto.subtle) return '';
        const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
        return Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, '0')).join('');
    }
    async function matches(raw) {
        const v = String(raw || '').toLowerCase().replace(/[\s\-_]/g, '');
        return v.length >= LEN && (await sha256(v.slice(-LEN))) === HASH;
    }
    const reduced = () => window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;

    function activate() {
        try { localStorage.setItem('fcm_unlocked', 'true'); } catch (e) { /* ignore */ }
        if (window.MVBApp && window.MVBApp.applyTheme) window.MVBApp.applyTheme('fcm');
    }

    function fire() {
        if (busy) return;
        busy = true;
        if (navigator.vibrate) { try { navigator.vibrate([30, 40, 30, 40, 30, 120, 200]); } catch (e) { /* ignore */ } }
        const stage = document.createElement('div');
        stage.className = 'fcm-stage';
        stage.setAttribute('aria-hidden', 'true');
        stage.innerHTML = `
            <div class="fcm-curtain"><i class="fcm-beam l"></i><i class="fcm-beam r"></i></div>
            <div class="fcm-claim"><span>Steig ein,&nbsp;…</span><b>wenn du Blau-Weiß bist!</b></div>
            <div class="fcm-wipe"></div>`;
        document.body.appendChild(stage);
        const curtain = stage.querySelector('.fcm-curtain');
        const tram = stage.querySelector('.fcm-wipe');   // blue-white stripes sweep right → left
        const end = () => {
            stage.classList.add('done');
            if (window.MVBApp && window.MVBApp.showToast) window.MVBApp.showToast('⚽💙 Blau-Weiß aktiviert – willkommen an Bord! 💙⚽', 'success');
            setTimeout(() => { stage.remove(); busy = false; }, 700);
        };
        if (reduced()) { activate(); stage.classList.add('on'); setTimeout(end, 600); return; }
        requestAnimationFrame(() => requestAnimationFrame(() => stage.classList.add('on')));
        setTimeout(() => {
            stage.classList.add('drive');
            activate();                                   // under the curtain for now
            const vw = window.innerWidth;
            const len = tram.getBoundingClientRect().width;
            const dist = vw + len + 40;
            const dur = 1500;
            const ease = (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);
            const t0 = performance.now();
            const step = (now) => {
                const p = Math.min(1, (now - t0) / dur);
                const x = vw - dist * ease(p);
                tram.style.transform = `translate3d(${x}px, 0, 0)`;
                const tail = Math.max(0, Math.min(vw, x + len));
                curtain.style.clipPath = `inset(0 ${vw - tail}px 0 0)`;
                if (p < 1) requestAnimationFrame(step); else end();
            };
            requestAnimationFrame(step);
        }, 1700);
    }

    document.addEventListener('input', async (e) => {
        const t = e.target;
        if (!t || t.tagName !== 'INPUT' || !t.closest('#unifiedSearchWidget') || busy) return;
        if (!(await matches(t.value))) return;
        t.value = '';
        t.dispatchEvent(new Event('input', { bubbles: true }));
        t.blur();
        fire();
    }, true);

    window.MVBSecretFCM = { play: fire };
})();
