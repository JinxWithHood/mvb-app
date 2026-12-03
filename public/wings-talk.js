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
            night: ['Die Stadt schläft. Wir nicht.', 'Nachts fahren nur noch die Mutigen. Und du.', 'Psst. Die letzten Bahnen gehören uns.', 'Dunkel draußen? Perfekt.',
                'Die Nachtlinien sind die ehrlichsten. Keiner tut so, als wär er wach.', 'Ich mag die Stadt, wenn sie still ist.', 'Wer jetzt noch fährt, hat Geschichten zu erzählen.', 'Nacht. Meine Lieblingszeit.'],
            morning: ['Aufstehen ist überbewertet. Bahnfahren nicht.', 'Kaffee, Jacke, los. Ich zähl die Minuten.', 'Guten Morgen, Schlafmütze. Die Bahn wartet nicht.', 'Frühaufsteher. Ich bin beeindruckt. Ein bisschen.',
                'Morgens sind alle grummelig. Ich auch. Aber charmant.', 'Zähne geputzt? Gut. Jetzt die Bahn kriegen.', 'Noch fünf Minuten liegen bleiben? Ich sag dir, ob das geht.', 'Der Tag fängt an. Ich bin bereit. Du?'],
            day: ['Wohin heute? Ich komm mit. Ob du willst oder nicht.', 'Mittag in Magdeburg. Mal sehen, wer heute zu spät ist.', 'Ich hab die Abfahrten im Blick. Du hast mich im Blick.', 'Heute läuft alles nach Plan. Fast.',
                'Die Bahnen fahren, ich pass auf. Arbeitsteilung.', 'Langweilig hier ohne Störungen. Nicht dass ich mir welche wünsche … oder doch?', 'Mitten am Tag und schon wieder unterwegs? Respekt.', 'Sag mir wohin, ich sag dir wann.'],
            evening: ['Feierabend? Dann ab nach Hause. Ich bring dich hin.', 'Die Sonne geht. Ich bleib.', 'Abends wird es schöner. Und dunkler.', 'Noch unterwegs? Ich pass auf dich auf.',
                'Der Tag war lang. Die Bahn hoffentlich pünktlich.', 'Abendstimmung. Die Lichter gehen an, ich werd wach.', 'Nach Hause oder noch irgendwohin? Ich frag nur.', 'Jetzt wird\'s gemütlich. Und ein bisschen unheimlich.'],
        },
        tab: {
            map: ['Die ganze Stadt auf einen Blick. Schön, oder?', 'Siehst du die kleinen Bahnen? Ich kenn jede einzelne.', 'Karte auf. Ich zeig dir, wo was los ist.', 'Von hier oben sieht alles so ordentlich aus. Ist es nicht.', 'Such dir eine Bahn aus. Ich verfolg sie mit dir.'],
            alerts: ['Störungen … ich hasse Störungen.', 'Mal schauen, wer heute wieder alles kaputt gemacht hat.', 'Schlechte Nachrichten zuerst? Mutig.', 'Baustellen, Umleitungen, Chaos. Mein Element.', 'Wenn da was kaputt ist, sag ich\'s dir. Laut.'],
            news: ['Neuigkeiten. Hoffentlich gute.', 'Lesen bildet. Sagt man.', 'Was gibt\'s Neues? Erzähl.', 'Nachrichten. Ich les mit. Über deine Schulter.'],
            departures: ['Wohin soll\'s gehen?', 'Abfahrten. Mein Lieblingsthema.', 'Welche Haltestelle? Ich hab sie alle im Kopf.', 'Lass uns schauen, was fährt.'],
            home: ['Zurück? Ich hab gewartet.', 'Da bist du ja wieder.', 'Startseite. Hier fängt alles an.'],
        },
        late: {
            small: ['+{d}? Die lassen dich warten. Frechheit.', '{d} Minuten. Gerade noch verzeihlich.', 'Die {l} trödelt ein bisschen. {d} Minuten.', '+{d}. Zeit genug für einen Blick in den Spiegel.'],
            mid: ['Die {l} hat {d} Minuten Verspätung. Ich würd ja schimpfen. Mach ich auch.', '{d} Minuten zu spät … Zeit für einen Kaffee. Oder Rache.', '+{d}?! Wer fährt die {l} heute, eine Schnecke?', '{d} Minuten. Ich hab schon Pläne geschmiedet, die schneller waren.'],
            big: ['+{d}. Das ist keine Verspätung mehr, das ist ein Lebensabschnitt.', '{d} Minuten?! Die {l} kann sich auf was gefasst machen.', 'Bei +{d} wärst du zu Fuß schon da. Nur so als Gedanke.', '{d} Minuten. Ich zünd gleich was an. Metaphorisch.'],
        },
        cancel: ['Ausfall. Natürlich. Heute wieder.', 'Eine Fahrt fällt aus. Ich such dir was anderes, versprochen.', 'Gestrichen?! Na toll.', 'Fällt aus. Wie meine Geduld.', 'Ausfall. Ich nehm das persönlich.', 'Die kommt nicht. Schau auf die nächste, ich hab sie schon im Blick.'],
        allgood: ['Alles pünktlich. Verdächtig.', 'Keine Verspätung. Ich bin fast enttäuscht.', 'Läuft. Ausnahmsweise.', 'Pünktlich wie ein Uhrwerk. Ein langweiliges Uhrwerk.', 'Alles im Plan. Ich hab nichts gemacht, ehrlich.', 'Keine einzige Verspätung. Ich glaub, ich träume.'],
        soon: ['Die {l} fährt gleich! Lauf!', 'In {m} Minute{s} kommt die {l}. Schuhe an. Jetzt.', '{m} Minute{s}! Wenn du rennst, schaffst du\'s. Vielleicht.'],
        empty: ['Hier fährt gerade nichts. Gruselig.', 'Leer. Nur du und ich. Und der Wind.', 'Keine Abfahrten. Vielleicht ist das ein Zeichen.'],
        journey: ['Die {l}? Gute Wahl.', 'Steig ein. Ich fahr mit.', 'Ich behalt die {l} für dich im Auge.', 'Halt dich fest.', 'Die {l}. Ich kenn den Fahrer. Nicht wirklich.', 'Fensterplatz, bitte. Für mich.', 'Schauen wir mal, wo die {l} gerade steckt.', 'Gute Fahrt. Ich bin bei dir.'],
        journeyLate: ['Die {l} trödelt. +{d}. Typisch.', 'Mit {d} Minuten Verspätung … ich mach mir Notizen.', '+{d} bei der {l}. Ich schreib das auf meine Liste.', 'Die {l} hat {d} Minuten verschlafen. Wie du heute Morgen.'],
        night: ['Nachtlinie. Die mag ich am liebsten.', 'Die {l} durch die Nacht. Romantisch. Irgendwie.', 'Nachts fahren, wenn alle schlafen. Wir sind die Coolen.'],
        train: ['Ein großer Zug. Raus aus der Stadt?', 'Mit dem {l} weg? Nimm mich mit.', 'Fernweh? Ich kenn das.'],
        bus: ['Bus? Auch okay. Ich bin nicht wählerisch.', 'Mit dem Bus. Hauptsache, du kommst an.'],
        station: {
            'hauptbahnhof': ['Hauptbahnhof. Hier fängt jedes Abenteuer an.', 'Der Hbf. Immer was los. Ich mag das.'],
            'hasselbachplatz': ['Hasselbachplatz. Hier wird\'s nachts erst richtig spannend.', 'Hassel. Feierabend oder Feierlaune?'],
            'alter markt': ['Alter Markt. Der Reiter wartet auf dich.', 'Mitten in der Stadt. Mittendrin, wie ich.'],
            'olvenstedt': ['Olvenstedt? Ganz schön weit draußen. Ich komm trotzdem mit.'],
            'westerhüsen': ['Westerhüsen. Endstation. Klingt dramatisch, oder?'],
            'neustadt': ['Neustadt. Gute Wahl.'],
            'sudenburg': ['Sudenburg. Ich hab da mal … ach, egal.'],
            'cracau': ['Cracau. Über die Elbe. Ich mag Brücken.'],
            'herrenkrug': ['Herrenkrug. Schön grün da. Zu grün für mich.'],
            'universität': ['Uni? Lernen. Brav. Ich bin stolz auf dich.'],
            'arena': ['Zum Stadion? Ich schrei mit.'],
            'stadion': ['Zum Stadion? Ich schrei mit.'],
            'zoo': ['Zoo! Ich will die Raubtiere sehen.'],
            'domplatz': ['Domplatz. Groß, alt, ein bisschen gruselig. Wie ich.'],
            'opernhaus': ['Opernhaus. Kultur? Du überraschst mich.'],
            'messe': ['Messe. Wichtige Leute, wichtige Sachen. Und du.'],
            'reform': ['Reform. Endstation. Weiter geht\'s nicht.'],
            'buckau': ['Buckau. Altes Industrieviertel. Gefällt mir.'],
        },
        away: ['{n} Tage. Ich hab gezählt.', 'Da bist du ja. {n} Tage, einfach so weg.', '{n} Tage ohne dich. Die Bahnen sind trotzdem gefahren. Ich hab aufgepasst.', '{n} Tage Funkstille. Ich bin nicht beleidigt. Ein bisschen.', 'Du warst {n} Tage weg. Ich hab die Federn gezählt. Alle.'],
        awayLong: ['Über eine Woche. Ich dachte schon, du hast mich vergessen.', 'So lange weg … ich war kurz davor, die Stadt anzuzünden. Kleiner Scherz. Vielleicht.', 'Wochen! Ich hab schon mit den Tauben geredet.', 'Endlich. Ich hab hier alles allein gemacht.'],
        often: ['Schon wieder du? … gut.', 'Zum {n}. Mal heute. Ich zähl mit.', 'Du kannst wohl nicht ohne mich.', 'Noch mal? Ich bin ja da.', '{n} Mal heute. Das ist schon fast süß.', 'Du checkst die Bahn öfter als ich blinzle.'],
        hello: {
            latenight: ['Es ist mitten in der Nacht. Warum bist du wach?', 'Schlaflos? Ich auch. Immer.', 'Um diese Uhrzeit? Du gefällst mir.'],
            morning: ['Guten Morgen. Wach bist du noch nicht, oder?', 'Morgen. Hast du geschlafen? Ich nicht.', 'Na, Frühaufsteher?'],
            day: ['Na?', 'Da bist du ja.', 'Ich hab auf dich gewartet.', 'Hey. Wohin heute?'],
            evening: ['Guten Abend. Endlich dunkel.', 'Abend. Lass uns was erleben.', 'Da bist du ja. Der Abend gehört uns.'],
            night: ['Gute Nacht? Noch lange nicht.', 'Na, noch unterwegs?', 'Nacht. Meine Zeit.'],
            friday: ['Freitag! Heute wird\'s laut.', 'Wochenende fast da. Ich spür das.'],
            weekend: ['Wochenende. Andere Taktung, gleiche Laune.', 'Samstag und Sonntag fahren die Bahnen seltener. Ich nicht.'],
            monday: ['Montag. Ich sag nichts. Ich schau nur.', 'Montag … wir schaffen das. Irgendwie.'],
        },
        click: {
            refresh: ['Nochmal? Es wird nicht besser.', 'Aktualisiert. Mit Liebe.', 'Frisch geladen. Wie meine Laune. Na ja.', 'Du traust mir nicht, oder?'],
            alertsRefresh: ['Nochmal schauen, ob was kaputt ist? Optimist.', 'Neu geladen. Chaos bleibt Chaos.'],
            now: ['Jetzt. Immer jetzt.', 'Zurück in die Gegenwart.'],
            swap: ['Hin und zurück, hm?', 'Umgedreht. Wie mein Magen bei Verspätungen.'],
            tram: ['Nur Trams. Gute Entscheidung.', 'Straßenbahnen. Die echten Helden.'],
            bus: ['Nur Busse? Mutig.', 'Busse. Auch die haben Gefühle.'],
            sbahn: ['S-Bahn. Schnell weg hier?'],
            regional: ['Regionalzüge. Raus aus der Stadt?', 'Züge! Groß und laut. Mag ich.'],
            all: ['Alles anzeigen. Ich mag Chaos.'],
            saver: ['Sparmodus? Ich spar nie.', 'Weniger Glitzer, mehr Akku. Langweilig, aber okay.'],
            delay: ['Pünktlichkeit. Mal sehen, wer sich blamiert.', 'Jetzt wird\'s peinlich für ein paar Linien.'],
            locate: ['Ich weiß, wo du bist. Kleiner Scherz. Oder?', 'Da bist du. Ich hab dich.'],
            fullscreen: ['Groß! Noch größer! Gut so.'],
            home: ['Zurück zur Mitte. Ordnung muss sein.'],
            vehicle: ['Die da? Gute Wahl.', 'Ich seh sie. Und sie sieht dich.', 'Die fährt gerade für dich. Na ja, auch.'],
            stop: ['Kerze an. Haltestelle aus dem Dunkel.', 'Diese Haltestelle? Gute Wahl.'],
            pin: ['Da ist was passiert. Ich hab\'s dir ja gesagt.', 'Störung. Ich hab hingeschaut, damit du nicht musst.'],
            blinkOff: ['Ich soll nicht mehr blinzeln? Dann starr ich dich eben an.', 'Gut. Augen auf. Für immer.'],
            blinkOn: ['Danke. Meine Augen brannten schon.', 'Blinzeln erlaubt. Endlich.'],
            news: ['Lies vor. Ich hör zu.'],
            options: ['Einstellungen. Du willst es genau wissen.'],
        },
        poke: ['Hey! Nicht pieksen.', 'Was?', 'Ja, ich bin echt. Fast.', 'Hihi.', 'Kitzelt.', 'Noch mal und ich beiß.', 'Du hast mich angetippt. Jetzt bist du mir was schuldig.', 'Ich hab dich auch gern. Glaub ich.'],
        pokeTooMuch: ['Okay, okay, ich geh ja schon.', 'Genug! Ich brauch Abstand. Fünf Sekunden.', 'Du bist unmöglich. Mag ich.'],
        idle: ['Noch da? Ich langweile mich.', 'Hallo? Erde an dich.', 'Du starrst. Ich merk das.', 'Wenn du nichts machst, mach ich was. Willst du das?'],
        back: ['Wieder da? Ich hab nicht gewartet. Okay, doch.', 'Da bist du ja wieder. Ich hab aufgepasst.', 'Zurück. Ich hab nichts angestellt. Fast nichts.'],
        offline: ['Funkloch. Ich bleib trotzdem.', 'Kein Netz. Die Abfahrten von vorhin hab ich noch.', 'Offline. Wir sind jetzt allein.'],
        online: ['Netz ist wieder da. Ich auch. Ich war nie weg.', 'Wieder online. Ich hab nichts verpasst. Du schon.'],
        bday: ['Alles Gute zum Geburtstag. Heute fährt jede Bahn nur für dich. Na ja, fast.', 'Geburtstag! Ich hab dir Federn mitgebracht. Und Chaos.', 'Happy Birthday. Noch ein Jahr älter, und immer noch der Beste.', 'Heute ist dein Tag. Ich hab extra nichts angezündet.'],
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
        bubble.addEventListener('click', (e) => { if (e.target.closest('.wt-girl')) poke(); else hide(); });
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
    const CHANCE = { tab: 0.35, departures: 0.5, journey: 0.45, click: 0.5 };
    const COOLDOWN = 35000, CLICK_COOLDOWN = 15000;
    const ready = (gap) => Date.now() - lastSay >= gap;
    const lateTier = (d) => (d >= 20 ? 'big' : d >= 10 ? 'mid' : 'small');
    function stationLine(name) {
        const n = String(name || '').toLowerCase();
        const key = Object.keys(L.station).find(k => n.includes(k));
        return key ? pick(L.station[key], lastText) : '';
    }
    function depMinutes(x) {
        const m = /^(\d{1,2}):(\d{2})/.exec(x.time || '');
        if (!m) return null;
        const t = new Date(); t.setHours(+m[1], +m[2] + (x.delay || 0), 0, 0);
        if (x.day_offset) t.setDate(t.getDate() + x.day_offset);
        return Math.round((t - Date.now()) / 60000);
    }
    function act(type, d = {}) {
        if (!active() || !talkOn()) return;
        let line = '';
        if (type === 'tab') {
            if (!ready(COOLDOWN) || Math.random() > CHANCE.tab) return;
            line = pick(L.tab[d.tab], lastText);
        } else if (type === 'departures') {
            if (!ready(COOLDOWN)) return;
            const deps = Array.isArray(d.deps) ? d.deps : [];
            const soon = deps.slice(0, 12);
            const cancelled = soon.find(x => x.cancelled);
            const late = soon.filter(x => !x.cancelled && (x.delay || 0) >= 5).sort((a, b) => b.delay - a.delay)[0];
            const first = soon.find(x => !x.cancelled);
            const mins = first ? depMinutes(first) : null;
            if (!deps.length) line = pick(L.empty, lastText);
            else if (cancelled) line = pick(L.cancel, lastText);                                   // these always count
            else if (late) line = fill(pick(L.late[lateTier(late.delay)], lastText), { d: late.delay, l: shortLine(late.line) });
            else if (mins != null && mins >= 0 && mins <= 2 && Math.random() < 0.6) {
                line = fill(pick(L.soon, lastText), { l: shortLine(first.line), m: Math.max(1, mins), s: Math.max(1, mins) === 1 ? '' : 'n' });
            } else if (Math.random() < 0.5) line = stationLine(d.station);
            if (!line && Math.random() < 0.35) line = pick(L.allgood, lastText);
            if (!line) return;
            if (!cancelled && !late && Math.random() > CHANCE.departures) return;
        } else if (type === 'journey') {
            if (!ready(COOLDOWN)) return;
            const dep = d.dep || {};
            const l = shortLine(dep.line);
            const kind = String(dep.type || '');
            if ((dep.delay || 0) >= 5) line = fill(pick(L.journeyLate, lastText), { l, d: dep.delay });
            else if (Math.random() > CHANCE.journey) return;
            else if (/^N\d/i.test(l)) line = fill(pick(L.night, lastText), { l });
            else if (['express', 'regional', 'sbahn'].includes(kind)) line = fill(pick(L.train, lastText), { l: String(dep.line || 'Zug') });
            else if (kind === 'bus' && Math.random() < 0.4) line = pick(L.bus, lastText);
            else line = fill(pick(L.journey, lastText), { l });
        } else if (type === 'click') {
            if (!ready(CLICK_COOLDOWN) || Math.random() > CHANCE.click) return;
            line = pick(L.click[d.what], lastText);
        } else if (type === 'fts') {
            line = d.text || '';
        }
        if (line) say(line);
    }
    const shortLine = (l) => String(l || 'Bahn').replace(/^(Tram|STR|Bus)\s+/i, '').trim();

    // buttons and things on the map she has an opinion about (only listened to in this design)
    const CLICKS = [
        ['#boardRefreshBtn, #routesRefreshBtn', 'refresh'], ['#refreshAlertsBtn', 'alertsRefresh'], ['#nowBtn', 'now'], ['#swapBtn', 'swap'],
        ['.filter-pill[data-filter="tram"]', 'tram'], ['.filter-pill[data-filter="bus"]', 'bus'], ['.filter-pill[data-filter="sbahn"]', 'sbahn'],
        ['.filter-pill[data-filter="regional"]', 'regional'], ['.filter-pill[data-filter="all"]', 'all'],
        ['#mapQualityBtn', 'saver'], ['#mapDelayBtn', 'delay'], ['#mapLocateBtn', 'locate'], ['#mapFullscreenBtn', 'fullscreen'], ['#mapHomeBtn', 'home'],
        ['.mv-icon', 'vehicle'], ['.hst-icon', 'stop'], ['.dz-pin', 'pin'], ['#planOptionsBtn', 'options'], ['.news-card', 'news'],
    ];
    document.addEventListener('click', (e) => {
        if (!active() || !e.target.closest) return;
        if (e.target.closest('#blinkToggleBtn')) {               // runs after the app switched it
            setTimeout(() => { if (talkOn()) say(pick(store.get('wings_blink') === 'off' ? L.click.blinkOff : L.click.blinkOn)); }, 60);
            return;
        }
        for (const [sel, what] of CLICKS) if (e.target.closest(sel)) { act('click', { what }); return; }
    }, true);

    // tapping her: she always answers (and gets enough of it)
    let pokes = 0, pokeT = null;
    function poke() {
        pokes++;
        clearTimeout(pokeT); pokeT = setTimeout(() => { pokes = 0; }, 8000);
        if (pokes >= 5) { pokes = 0; say(pick(L.pokeTooMuch), { force: true, ms: 2600 }); return; }
        say(pick(L.poke, lastText), { force: true });
        if (bubble) { bubble.classList.remove('poked'); void bubble.offsetWidth; bubble.classList.add('poked'); }
    }

    // idle, coming back, offline
    let lastInput = Date.now(), idleSaid = false, hiddenAt = 0;
    ['pointerdown', 'keydown', 'wheel', 'touchstart'].forEach(ev => document.addEventListener(ev, () => { lastInput = Date.now(); idleSaid = false; }, { passive: true, capture: true }));
    setInterval(() => {
        if (!active() || !talkOn() || document.hidden || idleSaid) return;
        if (Date.now() - lastInput > 4 * 60000 && ready(COOLDOWN)) { idleSaid = true; say(pick(L.idle, lastText)); }
    }, 20000);
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) { hiddenAt = Date.now(); return; }
        if (active() && talkOn() && hiddenAt && Date.now() - hiddenAt > 10 * 60000 && Math.random() < 0.6) setTimeout(() => say(pick(L.back, lastText)), 900);
        hiddenAt = 0;
    });
    window.addEventListener('offline', () => { if (active() && talkOn()) say(pick(L.offline)); });
    window.addEventListener('online', () => { if (active() && talkOn()) say(pick(L.online)); });

    function helloLine() {
        const n = new Date(), h = n.getHours(), wd = n.getDay();
        const H = L.hello;
        if (h >= 1 && h < 5) return pick(H.latenight);
        if (wd === 5 && h >= 15 && Math.random() < 0.6) return pick(H.friday);
        if ((wd === 0 || wd === 6) && Math.random() < 0.4) return pick(H.weekend);
        if (wd === 1 && h < 12 && Math.random() < 0.5) return pick(H.monday);
        return pick(h < 11 ? H.morning : h < 17 ? H.day : h < 22 ? H.evening : H.night);
    }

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
        if (!line && count === 1 && Math.random() < 0.55) line = helloLine();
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
