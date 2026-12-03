/* Nacht-Design: sie spricht mit dir.
 * – kleine Sprechblase mit ihr, die manchmal zu dem, was du gerade tust, etwas sagt
 *   (an/aus über das Sprechblasen-Symbol oben in der Leiste)
 * – merkt, wenn du lange weg warst oder heute schon oft da warst
 * – der Satz unter der Begrüßung auf der Startseite kommt von ihr
 * – Geburtstag: in der Suchleiste GEBURTSTAGTT.MM. eingeben (nur in diesem Design), am Tag wird gefeiert
 * – Tinten-Übergang beim Wechsel der Tabs
 * Alles hier wirkt NUR, solange das Design aktiv ist; beim Wechsel wird alles wieder entfernt.
 */
(function () {
    'use strict';
    const app = document.getElementById('app');
    if (!app) return;
    const active = () => app.classList.contains('theme-wings');
    const store = {
        get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
        set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } },
    };
    const reduced = () => !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);
    const talkOn = () => store.get('wings_talk') !== 'off';
    const pick = (arr, avoid) => {
        if (!arr || !arr.length) return '';
        let s = arr[Math.floor(Math.random() * arr.length)];
        if (arr.length > 1 && s === avoid) s = arr[(arr.indexOf(s) + 1) % arr.length];
        return s;
    };
    const ymd = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

    // ------------------------------------------------------------------ lines
    const L = {
        hero: {
            night: ['Die Stadt schläft. Wir nicht.', 'Nachts fahren nur noch die Mutigen. Und du.', 'Psst. Die letzten Bahnen gehören uns.', 'Dunkel draußen? Perfekt.'],
            morning: ['Aufstehen ist überbewertet. Bahnfahren nicht.', 'Kaffee, Jacke, los. Ich zähl die Minuten.', 'Guten Morgen, Schlafmütze. Die Bahn wartet nicht.', 'Frühaufsteher. Ich bin beeindruckt. Ein bisschen.'],
            day: ['Wohin heute? Ich komm mit. Ob du willst oder nicht.', 'Mittag in Magdeburg. Mal sehen, wer heute zu spät ist.', 'Ich hab die Abfahrten im Blick. Du hast mich im Blick.', 'Heute läuft alles nach Plan. Fast.'],
            evening: ['Feierabend? Dann ab nach Hause. Ich bring dich hin.', 'Die Sonne geht. Ich bleib.', 'Abends wird es schöner. Und dunkler.', 'Noch unterwegs? Ich pass auf dich auf.'],
        },
        tab: {
            map: ['Die ganze Stadt auf einen Blick. Schön, oder?', 'Siehst du die kleinen Bahnen? Ich kenn jede einzelne.', 'Karte auf. Ich zeig dir, wo was los ist.'],
            alerts: ['Störungen … ich hasse Störungen.', 'Mal schauen, wer heute wieder alles kaputt gemacht hat.', 'Schlechte Nachrichten zuerst? Mutig.'],
            news: ['Neuigkeiten. Hoffentlich gute.', 'Lesen bildet. Sagt man.'],
            departures: ['Wohin soll\'s gehen?', 'Abfahrten. Mein Lieblingsthema.'],
            home: ['Zurück? Ich hab gewartet.', 'Da bist du ja wieder.'],
        },
        late: ['+{d}? Die lassen dich warten. Frechheit.', 'Die {l} hat {d} Minuten Verspätung. Ich würd ja schimpfen. Mach ich auch.', '{d} Minuten zu spät … Zeit für einen Kaffee. Oder Rache.'],
        cancel: ['Ausfall. Natürlich. Heute wieder.', 'Eine Fahrt fällt aus. Ich such dir was anderes, versprochen.', 'Gestrichen?! Na toll.'],
        allgood: ['Alles pünktlich. Verdächtig.', 'Keine Verspätung. Ich bin fast enttäuscht.', 'Läuft. Ausnahmsweise.'],
        journey: ['Die {l}? Gute Wahl.', 'Steig ein. Ich fahr mit.', 'Ich behalt die {l} für dich im Auge.', 'Halt dich fest.'],
        journeyLate: ['Die {l} trödelt. +{d}. Typisch.', 'Mit {d} Minuten Verspätung … ich mach mir Notizen.'],
        away: ['{n} Tage. Ich hab gezählt.', 'Da bist du ja. {n} Tage, einfach so weg.', '{n} Tage ohne dich. Die Bahnen sind trotzdem gefahren. Ich hab aufgepasst.'],
        awayLong: ['Über eine Woche. Ich dachte schon, du hast mich vergessen.', 'So lange weg … ich war kurz davor, die Stadt anzuzünden. Kleiner Scherz. Vielleicht.'],
        often: ['Schon wieder du? … gut.', 'Zum {n}. Mal heute. Ich zähl mit.', 'Du kannst wohl nicht ohne mich.', 'Noch mal? Ich bin ja da.'],
        hello: ['Na?', 'Da bist du ja.', 'Ich hab auf dich gewartet.'],
        bday: ['Alles Gute zum Geburtstag. Heute fährt jede Bahn nur für dich. Na ja, fast.', 'Geburtstag! Ich hab dir Federn mitgebracht. Und Chaos.', 'Happy Birthday. Noch ein Jahr älter, und immer noch der Beste.'],
        bdaySaved: ['{d} – notiert. Ich vergess das nicht.', 'Am {d} also. Ich merk mir das. Für immer.'],
        bdayBad: ['Das Datum gibt\'s nicht. Versuch\'s nochmal: GEBURTSTAG und dann TT.MM.'],
    };
    const fill = (s, o) => s.replace(/\{(\w)\}/g, (_, k) => (o[k] != null ? o[k] : ''));

    // ------------------------------------------------------------------ hero line under the greeting
    function heroLine() {
        if (isBirthday()) return 'Heute ist dein Tag. Ich hab Federn mitgebracht.';
        const h = new Date().getHours();
        const slot = h < 5 || h >= 22 ? 'night' : h < 11 ? 'morning' : h < 17 ? 'day' : 'evening';
        const pool = L.hero[slot];
        // the same line for the whole part of the day
        const seed = [...(ymd() + slot)].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7);
        return pool[seed % pool.length];
    }

    // ------------------------------------------------------------------ bubble
    let bubble = null, hideT = null, typeT = null, lastText = '', lastSay = 0;
    function ensureBubble() {
        if (bubble) return bubble;
        bubble = document.createElement('div');
        bubble.className = 'wings-talk';
        bubble.setAttribute('role', 'status');
        bubble.setAttribute('aria-live', 'polite');
        // her picture: eyes open, and eyes closed for blinking (mouth closed in both)
        bubble.innerHTML = '<span class="wt-girl" aria-hidden="true">'
            + '<img class="g-a" src="assets/wt-a.webp" alt="" decoding="async">'
            + '<img class="g-b" src="assets/wt-b.webp" alt="" decoding="async"></span>'
            + '<div class="wt-say"><p class="wt-text"></p><button type="button" class="wt-x" aria-label="Schließen">×</button></div>';
        bubble.querySelector('.wt-x').addEventListener('click', (e) => { e.stopPropagation(); hide(); });
        bubble.addEventListener('click', hide);
        document.body.appendChild(bubble);
        return bubble;
    }
    // face: 'a' eyes open, 'b' eyes closed
    let blinkT = null;
    function face(f) { if (bubble) bubble.dataset.face = f; }
    function idleBlink() {
        clearTimeout(blinkT);
        blinkT = setTimeout(() => {
            if (!bubble || !bubble.classList.contains('on')) return;
            if (bubble.dataset.face === 'a') { face('b'); setTimeout(() => { if (bubble && bubble.dataset.face === 'b') face('a'); }, 160); }
            idleBlink();
        }, 1800 + Math.random() * 2200);
    }
    function hide() {
        clearTimeout(hideT); clearInterval(typeT); clearTimeout(blinkT);
        if (bubble) bubble.classList.remove('on');
    }
    function removeBubble() { hide(); if (bubble) { bubble.remove(); bubble = null; } }
    function say(text, opt = {}) {
        if (!active() || !text) return false;
        if (!opt.force && !talkOn()) return false;
        const b = ensureBubble();
        const p = b.querySelector('.wt-text');
        clearTimeout(hideT); clearInterval(typeT);
        lastText = text; lastSay = Date.now();
        b.classList.toggle('bday', !!opt.bday);
        b.classList.remove('on'); void b.offsetWidth; b.classList.add('on');
        face('a');
        if (reduced()) p.textContent = text;
        else {                                   // the text appears bit by bit, she blinks now and then
            let i = 0;
            p.textContent = '';
            typeT = setInterval(() => { i += 2; p.textContent = text.slice(0, i); if (i >= text.length) clearInterval(typeT); }, 30);
            idleBlink();
        }
        hideT = setTimeout(hide, opt.ms || Math.min(11000, 4800 + text.length * 45));
        return true;
    }

    // reactions to what you do: not every time, and not too often
    const CHANCE = { tab: 0.3, departures: 0.45, journey: 0.35 };
    const COOLDOWN = 40000;
    function act(type, d = {}) {
        if (!active() || !talkOn()) return;
        if (Date.now() - lastSay < COOLDOWN) return;
        let line = '';
        if (type === 'tab') {
            if (Math.random() > CHANCE.tab) return;
            line = pick(L.tab[d.tab], lastText);
        } else if (type === 'departures') {
            const deps = Array.isArray(d.deps) ? d.deps : [];
            const soon = deps.slice(0, 12);
            const cancelled = soon.find(x => x.cancelled);
            const late = soon.filter(x => !x.cancelled && (x.delay || 0) >= 5).sort((a, b) => b.delay - a.delay)[0];
            if (cancelled) line = pick(L.cancel, lastText);                    // these always count
            else if (late) line = fill(pick(L.late, lastText), { d: late.delay, l: shortLine(late.line) });
            else if (soon.length && Math.random() < 0.25) line = pick(L.allgood, lastText);
            else return;
            if (!cancelled && !late && Math.random() > CHANCE.departures) return;
        } else if (type === 'journey') {
            const dep = d.dep || {};
            const l = shortLine(dep.line);
            if ((dep.delay || 0) >= 5) line = fill(pick(L.journeyLate, lastText), { l, d: dep.delay });
            else if (Math.random() < CHANCE.journey) line = fill(pick(L.journey, lastText), { l });
            else return;
        } else if (type === 'fts') {
            line = d.text || '';
        }
        if (line) say(line);
    }
    const shortLine = (l) => String(l || 'Bahn').replace(/^(Tram|STR|Bus)\s+/i, '').trim();

    // ------------------------------------------------------------------ visits (away for days / many times today)
    let visitDone = false;
    function visit() {
        if (visitDone || !active()) return;
        visitDone = true;
        const today = ymd();
        const last = store.get('wings_last_seen');
        let count = 1;
        try { const c = JSON.parse(store.get('wings_visits') || '{}'); count = c.d === today ? (c.n || 0) + 1 : 1; } catch (e) { /* ignore */ }
        store.set('wings_visits', JSON.stringify({ d: today, n: count }));
        store.set('wings_last_seen', today);
        let line = '';
        if (last && last !== today) {
            const days = Math.round((new Date(today) - new Date(last)) / 86400000);
            if (days >= 8) line = pick(L.awayLong);
            else if (days >= 2) line = fill(pick(L.away), { n: days });
        }
        if (!line && count >= 5 && (count === 5 || count % 10 === 0)) line = fill(pick(L.often), { n: count });
        if (!line && count === 1 && Math.random() < 0.4) line = pick(L.hello);
        if (isBirthday() && store.get('wings_bday_said') !== today) {
            store.set('wings_bday_said', today);
            later(() => say(pick(L.bday), { force: true, bday: true, ms: 12000 }));
            return;
        }
        if (line) later(() => say(line));
    }
    // wait until the loading screen is gone, then a moment more
    function later(fn) {
        const t0 = Date.now();
        const tick = () => {
            if (!active()) return;
            if (document.getElementById('app-loading-screen') && Date.now() - t0 < 20000) { setTimeout(tick, 400); return; }
            setTimeout(() => { if (active()) fn(); }, 1800);
        };
        tick();
    }

    // ------------------------------------------------------------------ birthday
    function isBirthday() {
        const b = store.get('wings_bday');
        if (!b) return false;
        const d = new Date();
        return b === `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    }
    function setBirthday(dd, mm) {
        if (!active()) return false;
        const d = parseInt(dd, 10), m = parseInt(mm, 10);
        const ok = m >= 1 && m <= 12 && d >= 1 && d <= new Date(2024, m, 0).getDate();   // 2024: allows 29.02.
        if (!ok) { say(pick(L.bdayBad), { force: true }); return false; }
        store.set('wings_bday', `${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`);
        store.set('wings_bday_said', '');
        say(fill(pick(L.bdaySaved), { d: `${String(d).padStart(2, '0')}.${String(m).padStart(2, '0')}.` }), { force: true, bday: true });
        applyBirthday();
        return true;
    }
    let confetti = null;
    function applyBirthday() {
        const on = active() && isBirthday();
        app.classList.toggle('wings-bday', on);
        if (on && !confetti && !reduced()) {
            confetti = document.createElement('div');
            confetti.className = 'wings-confetti';
            confetti.setAttribute('aria-hidden', 'true');
            for (let i = 0; i < 46; i++) {
                const s = document.createElement('i');
                s.style.left = `${Math.random() * 100}%`;
                s.style.animationDelay = `${(Math.random() * 3.2).toFixed(2)}s`;
                s.style.animationDuration = `${(3.4 + Math.random() * 2.6).toFixed(2)}s`;
                s.className = ['c1', 'c2', 'c3', 'c4'][i % 4];
                confetti.appendChild(s);
            }
            document.body.appendChild(confetti);
            setTimeout(() => { if (confetti) { confetti.remove(); confetti = null; } }, 9000);
        } else if (!on && confetti) { confetti.remove(); confetti = null; }
    }

    // ------------------------------------------------------------------ ink transition between tabs
    let lastPointer = { x: innerWidth / 2, y: innerHeight / 2, t: 0 };
    document.addEventListener('pointerdown', (e) => { lastPointer = { x: e.clientX, y: e.clientY, t: Date.now() }; }, { passive: true, capture: true });
    function ink() {
        if (!active() || reduced() || Date.now() - lastPointer.t > 1500) return;      // only right after a tap/click
        const el = document.createElement('div');
        el.className = 'wings-ink';
        el.setAttribute('aria-hidden', 'true');
        el.style.setProperty('--ix', `${lastPointer.x}px`);
        el.style.setProperty('--iy', `${lastPointer.y}px`);
        document.body.appendChild(el);
        setTimeout(() => el.remove(), 900);
    }

    // ------------------------------------------------------------------ toggle button + theme changes
    const btn = document.getElementById('talkToggleBtn');
    function syncButton() {
        if (!btn) return;
        btn.hidden = !active();
        const on = talkOn();
        btn.classList.toggle('off', !on);
        btn.setAttribute('aria-pressed', String(on));
        btn.title = on ? 'Sprüche aus' : 'Sprüche an';
        btn.setAttribute('aria-label', btn.title);
    }
    if (btn) btn.addEventListener('click', () => {
        const on = !talkOn();
        store.set('wings_talk', on ? 'on' : 'off');
        syncButton();
        if (on) say(pick(['Ich bin wieder da.', 'Na endlich. Ich hatte so viel zu sagen.', 'Du hast mich vermisst. Gib\'s zu.']), { force: true });
        else { say('Schon gut. Ich bin still. … Vorerst.', { force: true, ms: 3200 }); }
    });

    function onTheme() {
        syncButton();
        if (active()) {
            applyBirthday();
            visit();
        } else {
            removeBubble();
            app.classList.remove('wings-bday');
            if (confetti) { confetti.remove(); confetti = null; }
            document.querySelectorAll('.wings-ink').forEach(e => e.remove());
            visitDone = false;
        }
    }
    document.addEventListener('mvb:theme', onTheme);
    document.addEventListener('mvb:act', (e) => {
        const d = e.detail || {};
        if (d.type === 'tab') ink();
        act(d.type, d);
    });
    // a new day may begin while the app is open (birthday at midnight)
    setInterval(() => { if (active()) applyBirthday(); }, 60000);
    onTheme();

    window.MVBWingsTalk = { say: (t) => say(t, { force: true }), heroLine, setBirthday, isBirthday, active };
})();
