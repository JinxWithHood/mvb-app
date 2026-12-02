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

    // ---- Anzeigetafel: the club's last result, and after a few seconds the next match ----
    const board = document.getElementById('fcmScore');
    const ROTATE_MS = 7000;
    let scoreTimer = null, rotateTimer = null, lastSig = '', data = null, view = 0;
    const esc = (t) => String(t == null ? '' : t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const apiBase = () => (window.MVBApp && window.MVBApp.apiBase) || '/api';
    const clean = (n) => String(n || '').replace(/^1\.\s*FC\s+/i, '').replace(/\s*\((Herren|Männer)\)/i, '').replace(/\s+\d{4}\/\d{2,4}\b/, '').replace(/^2\. Bundesliga/, '2. Fußball-Bundesliga').trim();
    const team = (t, us) => {
        const full = clean(t.name) || t.short, short = clean(t.short) || full;
        return `<span class="fcm-team${us ? ' us' : ''}"><span class="full">${esc(full)}</span><span class="short">${esc(short)}</span></span>`;
    };
    const compOf = (m) => [clean(m.competition), m.round].filter(Boolean).join(' · ');
    function countdown(ts) {
        const ms = ts * 1000 - Date.now();
        if (ms <= 0) return 'gleich';
        const mins = Math.round(ms / 60000);
        const d0 = new Date(); d0.setHours(0, 0, 0, 0);
        const days = Math.round((new Date(ts * 1000).setHours(0, 0, 0, 0) - d0) / 86400000);
        if (mins < 180) return mins < 60 ? `in ${mins} Min` : `in ${Math.floor(mins / 60)} Std ${mins % 60} Min`;
        if (days === 0) return 'Heute';
        if (days === 1) return 'Morgen';
        return `in ${days} Tagen`;
    }
    function paneLast(m) {
        const when = m.live ? 'läuft gerade' : new Date(m.kickoff * 1000).toLocaleDateString('de-DE', { weekday: 'short', day: '2-digit', month: '2-digit' });
        const verdict = m.live ? 'LIVE' : { win: 'Sieg', draw: 'Remis', loss: 'Niederlage' }[m.outcome] || '';
        return `<div class="fcm-pane ${m.live ? 'live' : 'o-' + (m.outcome || 'none')}" aria-label="${m.live ? 'Aktuelles' : 'Letztes'} Spiel: ${esc(clean(m.home.name))} ${m.goalsHome} zu ${m.goalsAway} ${esc(clean(m.away.name))}">
            <div class="fcm-score-top"><span>${m.live ? 'Aktuelles Spiel' : 'Letztes Spiel'}</span><span>${esc(when)}</span></div>
            <div class="fcm-score-row">${team(m.home, m.weAreHome)}<span class="fcm-goals"><b>${m.goalsHome}</b><i>:</i><b>${m.goalsAway}</b></span>${team(m.away, !m.weAreHome)}</div>
            <div class="fcm-score-bottom"><span class="fcm-verdict">${verdict}${m.extra ? ' ' + esc(m.extra) : ''}</span><span>${esc(compOf(m))}</span></div>
        </div>`;
    }
    function paneNext(n) {
        const d = new Date(n.kickoff * 1000);
        const when = d.toLocaleDateString('de-DE', { weekday: 'short', day: '2-digit', month: '2-digit' }) + ' · ' + d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
        const hhmm = d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' }).split(':');
        return `<div class="fcm-pane o-next" aria-label="Nächstes Spiel: ${esc(clean(n.home.name))} gegen ${esc(clean(n.away.name))}, ${esc(when)}">
            <div class="fcm-score-top"><span>Nächstes Spiel</span><span>${esc(when)}</span></div>
            <div class="fcm-score-row">${team(n.home, n.weAreHome)}<span class="fcm-goals fcm-kick"><b>${hhmm[0]}</b><i>:</i><b>${hhmm[1]}</b></span>${team(n.away, !n.weAreHome)}</div>
            <div class="fcm-score-bottom"><span class="fcm-verdict">${esc(countdown(n.kickoff))}</span><span>${esc(compOf(n))}</span></div>
        </div>`;
    }
    function panes() {
        if (!data) return [];
        const out = [];
        if (data.match) out.push(paneLast(data.match));
        if (data.next && !(data.match && data.match.live)) out.push(paneNext(data.next));   // during a match: only the live score
        return out;
    }
    function show(i, animate) {
        const list = board.querySelectorAll('.fcm-pane');
        if (!list.length) return;
        view = i % list.length;
        list.forEach((p, k) => p.classList.toggle('on', k === view));
        board.querySelectorAll('.fcm-dot').forEach((p, k) => p.classList.toggle('on', k === view));
        if (animate) { board.classList.remove('flip'); void board.offsetWidth; board.classList.add('flip'); }
    }
    function startRotation() {
        clearInterval(rotateTimer);
        if (board.querySelectorAll('.fcm-pane').length > 1) rotateTimer = setInterval(() => { if (!document.hidden) show(view + 1, true); }, ROTATE_MS);
    }
    function renderScore(d) {
        if (!board) return;
        data = d && (d.match || d.next) ? d : null;
        const list = panes();
        if (!list.length) { board.hidden = true; board.innerHTML = ''; lastSig = ''; clearInterval(rotateTimer); return; }
        const sig = JSON.stringify(data) + new Date().toDateString();
        if (sig === lastSig) { board.hidden = false; return; }
        lastSig = sig;
        board.className = 'fcm-score';
        board.innerHTML = list.join('') + (list.length > 1 ? `<div class="fcm-dots">${list.map(() => '<i class="fcm-dot"></i>').join('')}</div>` : '');
        board.hidden = false;
        show(Math.min(view, list.length - 1), false);
        startRotation();
    }
    if (board) board.addEventListener('click', () => {           // tap: next board right away
        if (board.querySelectorAll('.fcm-pane').length < 2) return;
        show(view + 1, true);
        startRotation();
    });
    async function loadScore() {
        clearTimeout(scoreTimer);
        const a = app();
        if (!a || !a.classList.contains('theme-fcm')) { renderScore(null); return; }
        let d = data;
        try {
            const res = await fetch(`${apiBase()}/club/last-match`, { cache: 'no-store' });
            if (res.ok) { const j = await res.json(); d = { match: j.match || null, next: j.next || null }; }
        } catch (e) { /* offline: keep what is shown */ }
        if (!a.classList.contains('theme-fcm')) { renderScore(null); return; }
        renderScore(d);
        const live = d && d.match && d.match.live;
        const soon = d && d.next && d.next.kickoff * 1000 - Date.now() < 15 * 60000;
        scoreTimer = setTimeout(loadScore, live || soon ? 90000 : 10 * 60000);
    }
    function onTheme() { applyBg(); loadScore(); }
    document.addEventListener('mvb:theme', onTheme);
    document.addEventListener('visibilitychange', () => { if (!document.hidden && app() && app().classList.contains('theme-fcm')) loadScore(); });
    onTheme();

    window.MVBSecretFCM = { play: fire };
})();
