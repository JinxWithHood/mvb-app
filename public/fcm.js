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

    // ---- Bahn-Hintergründe: the button next to the skin button flips through the tram photos ----
    const BGS = ['', 'fcm-bg-2'];                     // '' = the first photo (default)
    const bgBtn = document.getElementById('fcmBgBtn');
    const app = () => document.getElementById('app');
    const bgIndex = () => { try { const i = parseInt(localStorage.getItem('fcm_bg') || '0', 10); return i >= 0 && i < BGS.length ? i : 0; } catch (e) { return 0; } };
    function applyBg() {
        const a = app();
        if (!a) return;
        BGS.forEach(c => c && a.classList.remove(c));
        const on = a.classList.contains('theme-fcm');
        if (on && BGS[bgIndex()]) a.classList.add(BGS[bgIndex()]);
        if (bgBtn) bgBtn.hidden = !on;
    }
    if (bgBtn) bgBtn.addEventListener('click', () => {
        const next = (bgIndex() + 1) % BGS.length;
        try { localStorage.setItem('fcm_bg', String(next)); } catch (e) { /* ignore */ }
        const a = app();
        if (a) { a.classList.remove('fcm-bg-swap'); void a.offsetWidth; a.classList.add('fcm-bg-swap'); setTimeout(() => a.classList.remove('fcm-bg-swap'), 700); }
        applyBg();
        if (navigator.vibrate) { try { navigator.vibrate(15); } catch (e) { /* ignore */ } }
    });

    // ---- Anzeigetafel: always the club's last result in this design ----
    const board = document.getElementById('fcmScore');
    let scoreTimer = null, lastSig = '';
    const esc = (t) => String(t == null ? '' : t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const apiBase = () => (window.MVBApp && window.MVBApp.apiBase) || '/api';
    const clean = (n) => String(n || '').replace(/^1\.\s*FC\s+/i, '').replace(/\s+\d{4}\/\d{4}$/, '').trim();
    function renderScore(m) {
        if (!board) return;
        if (!m) { board.hidden = true; board.innerHTML = ''; lastSig = ''; return; }
        const sig = JSON.stringify(m);
        if (sig === lastSig) { board.hidden = false; return; }
        lastSig = sig;
        const day = new Date(m.kickoff * 1000);
        const when = m.live ? 'läuft gerade' : day.toLocaleDateString('de-DE', { weekday: 'short', day: '2-digit', month: '2-digit' });
        const verdict = m.live ? 'LIVE' : { win: 'Sieg', draw: 'Remis', loss: 'Niederlage' }[m.outcome] || '';
        const team = (t, us) => {
            const full = clean(t.name) || t.short, short = clean(t.short) || full;
            return `<span class="fcm-team${us ? ' us' : ''}"><span class="full">${esc(full)}</span><span class="short">${esc(short)}</span></span>`;
        };
        const comp = [clean(m.competition), m.round].filter(Boolean).join(' · ');
        board.className = `fcm-score ${m.live ? 'live' : 'o-' + (m.outcome || 'none')}`;
        board.innerHTML = `
            <div class="fcm-score-top"><span>${m.live ? 'Aktuelles Spiel' : 'Letztes Spiel'}</span><span>${esc(when)}</span></div>
            <div class="fcm-score-row">
                ${team(m.home, m.weAreHome)}
                <span class="fcm-goals"><b>${m.goalsHome}</b><i>:</i><b>${m.goalsAway}</b></span>
                ${team(m.away, !m.weAreHome)}
            </div>
            <div class="fcm-score-bottom"><span class="fcm-verdict">${verdict}${m.extra ? ' ' + esc(m.extra) : ''}</span><span>${esc(comp)}</span></div>`;
        board.setAttribute('aria-label', `${m.live ? 'Aktuelles' : 'Letztes'} Spiel: ${clean(m.home.name)} ${m.goalsHome} zu ${m.goalsAway} ${clean(m.away.name)}`);
        board.hidden = false;
    }
    async function loadScore() {
        clearTimeout(scoreTimer);
        const a = app();
        if (!a || !a.classList.contains('theme-fcm')) { renderScore(null); return; }
        let m = null;
        try {
            const res = await fetch(`${apiBase()}/club/last-match`, { cache: 'no-store' });
            if (res.ok) m = (await res.json()).match || null;
        } catch (e) { /* offline: keep what is shown */ if (lastSig) m = JSON.parse(lastSig); }
        if (!a.classList.contains('theme-fcm')) { renderScore(null); return; }
        renderScore(m);
        scoreTimer = setTimeout(loadScore, m && m.live ? 90000 : 10 * 60000);
    }
    function onTheme() { applyBg(); loadScore(); }
    document.addEventListener('mvb:theme', onTheme);
    document.addEventListener('visibilitychange', () => { if (!document.hidden && app() && app().classList.contains('theme-fcm')) loadScore(); });
    onTheme();

    window.MVBSecretFCM = { play: fire };
})();
